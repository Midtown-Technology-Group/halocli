from __future__ import annotations

import asyncio
import difflib
import json
import mimetypes
import re
import time
import webbrowser
from datetime import date
from pathlib import Path
from typing import cast, Annotated, Any
from urllib.parse import quote

import httpx
import typer

from halocli import __version__
from halocli.auth import DEFAULT_CALLBACK_PORT, build_login_request, wait_for_callback
from halocli.catalog import DEFAULT_SEARCH_LIMIT, MAX_SEARCH_LIMIT, search_catalog
from halocli.client import HaloClient
from halocli.config import AuthMode, HaloProfile, load_profile, save_profile, update_profile
from halocli.discovery import DiscoveryStatus, discover_auth
from halocli.errors import HaloCLIError, classify_error, diagnose_permission_failure
from halocli.models import TokenPayload
from halocli.monitoring import (
    STREAM_BY_NAME,
    collect_snapshot,
    issues_only,
    parse_since,
)
from halocli.output import progress, render, render_error, warn
from halocli.labels import hydrate_items
from halocli.resources import RESOURCES, HaloResource, ResourceOperation, get_resource
from halocli.schema import load_spec
from halocli.schema import validate_request as validate_schema_request
from halocli.token_cache import KeyringTokenCache, TokenCache
from halocli.mirror import (
    CORE_SYNC_RESOURCES,
    DEFAULT_SYNC_LIMIT,
    MirrorMissingError,
    default_mirror_path,
    open_existing,
    sync_resources,
)
from halocli.ops import DEFAULT_CLOSED_STATUSES, OpsError, run_standup, run_triage
from halocli.bulk import (
    BULK_PREVIEW_LIMIT,
    BulkError,
    execute_plan,
    parse_jsonl,
    plan_problems,
    preview_plan,
)
from halocli.sqlguard import SQLGuardError, validate_halo_select, validate_select_only
from halocli.writes import delete_resource, execute_write
from halocli.todo import (
    GraphMicrosoftTodoRepository,
    HaloTodoRepository,
    JsonMicrosoftTodoRepository,
    appointment_payload,
    import_tasks,
    preview_import,
)
from halocli.utils import DEFAULT_LIST_LIMIT, list_all, normalize_halo_result


app = typer.Typer(help="HaloPSA CLI for safe operator and automation workflows.")
auth_app = typer.Typer(help="Authentication helpers.")
todo_app = typer.Typer(help="Create and preview lightweight Halo Todo tasks.")
monitoring_app = typer.Typer(
    help="Read Halo's backend service monitoring tabs (logs, queues, health)."
)
app.add_typer(auth_app, name="auth")
app.add_typer(todo_app, name="todo")
app.add_typer(monitoring_app, name="monitoring")


def main() -> None:
    app()


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"halocli {__version__}")
        raise typer.Exit()


@app.callback()
def global_options(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-v",
            callback=_version_callback,
            is_eager=True,
            help="Show version and exit.",
        ),
    ] = False,
) -> None:
    # intentionally empty: this callback exists only to register the
    # eager --version option; typer invokes the callback, not a body.
    return None


@app.command()
def configure(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    tenant_url: Annotated[str, typer.Option("--tenant-url", prompt=True)] = "",
    client_id: Annotated[str, typer.Option("--client-id", prompt=True)] = "",
    client_secret: Annotated[
        str | None,
        typer.Option("--client-secret", hide_input=True, confirmation_prompt=False),
    ] = None,
    scope: Annotated[str, typer.Option("--scope")] = "all",
    auth_mode: Annotated[
        str,
        typer.Option(
            "--auth-mode",
            help="Auth mode: client-credentials, halo-interactive, or entra-broker.",
        ),
    ] = "client-credentials",
) -> None:
    normalized_auth_mode = _normalize_auth_mode(auth_mode)
    saved = save_profile(
        profile,
        HaloProfile(
            tenant_url=tenant_url,
            client_id=client_id,
            client_secret=client_secret,
            scope=scope,
            auth_mode=normalized_auth_mode,
        ),
    )
    typer.echo(
        f"Saved profile '{profile}' to {saved}. Prefer HALO_CLIENT_SECRET for shared machines."
    )


@auth_app.command("test")
def auth_test(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    _run(_auth_test(profile=profile, output=output))


@auth_app.command("whoami")
def auth_whoami(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    check: Annotated[
        list[str] | None,
        typer.Option(
            "--check",
            help="Probe an endpoint (GET, read-only) and report whether it is "
            "reachable with the current token. Repeatable.",
        ),
    ] = None,
) -> None:
    _run(_auth_whoami(profile=profile, output=output, check=check or []))


@auth_app.command("discover")
def auth_discover(
    tenant_url: Annotated[str, typer.Option("--tenant-url")] = "",
    profile: Annotated[str | None, typer.Option("--profile")] = None,
    save: Annotated[bool, typer.Option("--save")] = False,
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    _run(_auth_discover(tenant_url=tenant_url, profile=profile, save=save, output=output))


@auth_app.command("login")
def auth_login(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    allow_file_token_cache: Annotated[bool, typer.Option("--allow-file-token-cache")] = False,
    callback_port: Annotated[int, typer.Option("--callback-port")] = DEFAULT_CALLBACK_PORT,
    timeout_seconds: Annotated[int, typer.Option("--timeout-seconds")] = 180,
) -> None:
    try:
        halo_profile = load_profile(profile)
    except ValueError:
        _refuse_unconfirmed_login(profile)
    if halo_profile.auth_mode != "halo_interactive" or not halo_profile.interactive_discovered:
        _refuse_unconfirmed_login(profile)
    login_request = build_login_request(halo_profile, port=callback_port)
    typer.echo("Opening Halo login in your browser...")
    typer.echo(f"If the browser does not open, visit:\n{login_request.authorization_url}")
    webbrowser.open(login_request.authorization_url)
    code = wait_for_callback(login_request, timeout_seconds=timeout_seconds)
    _run(
        _auth_login_exchange(
            profile=profile,
            halo_profile=halo_profile,
            code=code,
            redirect_uri=login_request.redirect_uri,
            code_verifier=login_request.code_verifier,
            allow_file_token_cache=allow_file_token_cache,
        )
    )


@auth_app.command("logout")
def auth_logout(
    profile: Annotated[str, typer.Option("--profile")] = "default",
) -> None:
    deleted = _delete_token(profile)
    render({"ok": True, "profile": profile, "deleted": deleted}, output="json")


def _operation_help(op: ResourceOperation) -> str:
    """One-line help for a nested operation (shown in resource and op listings)."""
    return f"{op.method} {op.path} — {op.summary} [{op.verification}]"


def _operation_command(resource: HaloResource, op: ResourceOperation):
    """Build the callback for one nested operation subcommand.

    `op` arrives as a parameter of this factory rather than as a loop variable
    closed over by a nested function: every generated command therefore binds its
    own operation, which is what keeps the `for op in resource.operations`
    registration loop from late-binding every command to the last operation.
    """

    def command(
        args: Annotated[list[str], typer.Argument()] = [],
        param: Annotated[list[str] | None, typer.Option("--param")] = None,
        data: Annotated[
            str | None,
            typer.Option("--data", help="JSON file path or inline JSON body."),
        ] = None,
        file: Annotated[
            Path | None,
            typer.Option("--file", help="File to upload (multipart operations only)."),
        ] = None,
        save: Annotated[
            Path | None,
            typer.Option("--save", help="Write a binary response to this path."),
        ] = None,
        profile: Annotated[str, typer.Option("--profile")] = "default",
        output: Annotated[str, typer.Option("--output", "-o")] = "json",
        apply: Annotated[
            bool, typer.Option("--apply", help="Execute the write (requires --yes).")
        ] = False,
        yes: Annotated[
            bool, typer.Option("--yes", help="Confirm the write (requires --apply).")
        ] = False,
    ) -> None:
        # Usage guards run before anything else: a wrong shape must never reach
        # the network or even load a profile.
        if len(args) != len(op.args):
            expected = ", ".join(op.args)
            expected_part = f": {expected}" if expected else ""
            raise typer.BadParameter(
                f"{op.name} expects {len(op.args)} path argument(s){expected_part}; got {len(args)}"
            )
        if not op.write and data is not None:
            raise typer.BadParameter("--data is only valid for write operations")
        if file is not None and not op.multipart:
            raise typer.BadParameter("--file is only valid for multipart operations")
        if file is not None and not file.is_file():
            raise typer.BadParameter(f"--file does not exist or is not a file: {file}")
        if not op.write and (apply or yes):
            raise typer.BadParameter("apply/yes are only valid for write operations")
        if save is not None and save.is_dir():
            raise typer.BadParameter(f"--save must be a file path, not a directory: {save}")

        params = _parse_params(param or [])
        path = _build_operation_path(op, args)

        if op.write:
            execute = _resolve_apply(apply, yes)
        else:
            # Reads never take confirmation flags (rejected above) and always run.
            execute = True
        if op.multipart and execute and file is None:
            raise typer.BadParameter("--file is required to apply this multipart operation")
        if op.write and op.body and data is None:
            raise typer.BadParameter(f"{op.name} requires --data (JSON body).")
        body = _load_data_argument(data) if op.write else None

        if op.write and not execute:
            # Preview: zero network calls, so no profile/client is needed.
            render(
                {
                    "ok": True,
                    "apply": False,
                    "resource": resource.name,
                    "operation": op.name,
                    "method": op.method,
                    "endpoint": path,
                    "params": params,
                    "body": body,
                    "file": _file_preview(file),
                    "verification": op.verification,
                },
                output=output,
            )
            return

        _run(
            _run_operation(
                resource=resource,
                op=op,
                path=path,
                params=params,
                body=body,
                file=file,
                save=save,
                profile=profile,
                output=output,
            )
        )

    return command


# --- Report-specific operations (issue #15) ---------------------------------
#
# `reports run` and `reports clone` are declared like any other ResourceOperation
# -- so the coverage oracle verifies them against the vendored spec and
# `halocli reports --help` lists them with method/path/summary -- but each needs
# behaviour the generic dispatcher cannot express: run shapes a multi-megabyte
# execution response (and must surface Halo's row cap and load_error), clone
# derives its body from another report rather than taking `--data`.

# Fields identifying a stored report rather than describing it. POST /Report
# upserts on `id`, so a clone must drop every one of them or Halo would update
# the source instead of creating a copy. Derived from a hand-built clone whose
# creation was verified live (new id, distinct guid, source unchanged after).
REPORT_IDENTITY_FIELDS = frozenset(
    {
        "_canupdate",
        "alreadyconverted",
        "apiquery_id",
        "builtinid",
        "created_by",
        "csv_attachment_id",
        "csv_attachment_link",
        "date_created",
        "guid",
        "id",
        "is_onlinerepository_report",
        "is_published",
        "json_attachment_id",
        "json_attachment_link",
        "last_updated",
        "last_updated_by",
        "local_library_id",
        "online_datasource_id",
        "online_id",
        "pdf_attachment_id",
        "published_id",
        "systemreportid",
        "xls_attachment_id",
        "xls_attachment_link",
    }
)

# Fields compared before/after the clone to prove the source was not modified.
REPORT_SOURCE_FIELDS = (
    "guid",
    "name",
    "sql",
    "description",
    "availablefields",
    "is_published",
    "published_id",
)

# Halo's execution wrapper returns at most this many rows (measured: 50,000
# returned from a 135,148-row table). The response carries no cap indicator, so
# a full row count is the only signal available -- warn rather than let a
# truncated set read as complete.
REPORT_ROW_CAP = 50_000


def _report_run_command(resource: HaloResource, op: ResourceOperation):
    """`halocli reports run <id>`: execute a report and shape its result set."""

    def command(
        args: Annotated[list[str], typer.Argument()] = [],
        param: Annotated[list[str] | None, typer.Option("--param")] = None,
        limit: Annotated[
            int,
            typer.Option(
                "--limit",
                help=(
                    "Rows to include in the output. Halo still sends every row it "
                    f"has (up to {REPORT_ROW_CAP:,}), so a small limit keeps the "
                    "payload readable without a second request."
                ),
            ),
        ] = 20,
        timeout: Annotated[
            float,
            typer.Option(
                "--timeout",
                help=(
                    "Seconds to wait for Halo to execute the report. Default 120 "
                    "because execution loads every row (up to 50,000) and Halo's "
                    "own gateway answers 504 at roughly 60s -- a value below that "
                    "just trades a server error for a client one."
                ),
            ),
        ] = 120.0,
        profile: Annotated[str, typer.Option("--profile")] = "default",
        output: Annotated[str, typer.Option("--output", "-o")] = "json",
    ) -> None:
        if len(args) != len(op.args):
            expected = ", ".join(op.args)
            expected_part = f": {expected}" if expected else ""
            raise typer.BadParameter(
                f"{op.name} expects {len(op.args)} path argument(s){expected_part}; got {len(args)}"
            )
        if limit < 1:
            raise typer.BadParameter("--limit must be at least 1")
        if timeout <= 0:
            raise typer.BadParameter("--timeout must be greater than 0")
        params = _parse_params(param or [])
        # `run` means "execute": force the load flag last so a stray
        # `--param loadreport=false` cannot turn this into a definition fetch.
        params["loadreport"] = "true"
        path = _build_operation_path(op, args)

        result = _run(
            _run_report(
                resource=resource,
                op=op,
                path=path,
                params=params,
                limit=limit,
                timeout=timeout,
                profile=profile,
            )
        )
        if not result.get("ok"):
            # A failed query still returns HTTP 200 from Halo, so this is the
            # only place it can surface; send it to stderr and exit non-zero
            # rather than rendering a payload that looks successful.
            render_error(result)
            raise typer.Exit(1)
        render(result, output=output, table_fields=result.get("columns"))

    return command


def _execution_failure(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    category: str,
    status_code: int | None,
    error: str,
    detail: str | None = None,
    diagnostic: str = "",
) -> dict[str, Any]:
    """Shape a failed execution so the caller can render it and exit 1.

    Three distinct failures arrive here and all of them would otherwise look
    identical or empty: Halo's 504 (its own gateway gives up at ~60s), a client
    timeout (httpx exceptions stringify to ``""``), and permission denials.
    """
    payload: dict[str, Any] = {
        "ok": False,
        "resource": resource.name,
        "operation": op.name,
        "method": op.method,
        "endpoint": path,
        "category": category,
        "status_code": status_code,
        "error": error,
    }
    if detail:
        payload["hint"] = detail
    if diagnostic:
        payload["diagnostic"] = diagnostic
    return payload


def _execution_hint(status_code: int | None, category: str) -> str | None:
    """Actionable next step for the two slow-execution failure modes."""
    if status_code == 504:
        return (
            "Halo's gateway timed out executing this report (measured: ~60s before "
            f"it answers 504, and results cap at {REPORT_ROW_CAP:,} rows). Narrow "
            "the report by date or filters, or split it into smaller reports."
        )
    if category == "timeout":
        return (
            f"The client stopped waiting for Halo. Execution loads every row Halo "
            f"has (up to {REPORT_ROW_CAP:,}); raise --timeout, or narrow the report."
        )
    return None


async def _execute_report_request(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    method: str,
    profile: str,
    # per-query timeout is intentional (gateway deadline) - see the caller
    timeout: float,  # NOSONAR
    params: dict[str, str] | None = None,
    json_body: Any = None,
) -> tuple[Any, dict[str, Any] | None]:
    """Send one report execution request; return (body, failure payload).

    Execution is never retried: Halo's 504 is a gateway deadline on a query
    that already ran, not a transient blip (measured: ~60s to 504, repeatably).
    Retrying would re-run the same multi-second query up to max_retries times,
    turning a clear one-minute failure into a four-minute hang.
    """
    halo_profile = load_profile(profile)
    exec_profile = halo_profile.model_copy(update={"max_retries": 0})
    try:
        async with HaloClient(exec_profile, profile_name=profile) as client:
            body = await client.request(
                method,
                path,
                params=params,
                json_body=json_body,
                timeout=timeout,
            )
    except HaloCLIError as exc:
        # Includes Halo's own 504: its gateway gives up at ~60s on a large
        # report, which is a server limit no client timeout can fix.
        return None, _execution_failure(
            resource=resource,
            op=op,
            path=path,
            category=exc.category,
            status_code=exc.status_code,
            error=str(exc) or type(exc).__name__,
            detail=_execution_hint(exc.status_code, exc.category),
            diagnostic=diagnose_permission_failure(exc),
        )
    except Exception as exc:  # httpx timeouts stringify to ""
        err = classify_error(exc)
        return None, _execution_failure(
            resource=resource,
            op=op,
            path=path,
            category=err.category,
            status_code=err.status_code,
            error=str(exc) or str(err),
            detail=_execution_hint(err.status_code, err.category),
        )
    return body, None


async def _run_report(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    params: dict[str, str],
    limit: int,
    # per-report timeout is intentional (gateway deadline) - see the caller
    timeout: float,  # NOSONAR
    profile: str,
) -> dict[str, Any]:
    body, failure = await _execute_report_request(
        resource=resource,
        op=op,
        path=path,
        method="GET",
        profile=profile,
        timeout=timeout,
        params=params,
    )
    if failure is not None:
        return failure

    payload: dict[str, Any] = {
        "ok": True,
        "resource": resource.name,
        "operation": op.name,
        "method": op.method,
        "endpoint": path,
    }
    if not isinstance(body, dict):
        payload.update(
            ok=False,
            category="validation",
            error=f"Unexpected response shape from Halo: expected an object, got {type(body).__name__}",
        )
        return payload

    report = body.get("report")
    if not isinstance(report, dict):
        payload.update(
            ok=False,
            category="validation",
            error="Response has no 'report' object; Halo did not execute this report",
        )
        return payload
    if report.get("load_error"):
        # Halo reports query failures with HTTP 200, so nothing else would flag it.
        payload.update(
            ok=False,
            category="validation",
            status_code=200,
            error=f"Halo could not execute this report: {report['load_error']}",
        )
        return payload

    rows = report.get("rows")
    if rows is None:
        payload.update(
            ok=False,
            category="validation",
            error="Report executed but returned no 'rows' and no load_error",
        )
        return payload
    if not isinstance(rows, list):
        payload.update(
            ok=False,
            category="validation",
            error=f"Unexpected rows shape: {type(rows).__name__}",
        )
        return payload

    columns = list(rows[0].keys()) if rows and isinstance(rows[0], dict) else []
    if not columns:
        # An empty result still has a defined shape, and Halo echoes it in the
        # envelope as `availablefields` (verified present in the execution
        # response for reports 5, 143 and 146, matching row keys exactly there).
        # Without this a zero-row run reports no columns at all, so
        # `--output table` renders nothing.
        available = body.get("availablefields")
        if isinstance(available, str):
            columns = [line.strip() for line in available.splitlines() if line.strip()]
    payload.update(
        id=body.get("id"),
        name=body.get("name"),
        row_count=len(rows),
        count=min(limit, len(rows)),
        columns=columns,
        items=rows[:limit],
    )
    if len(rows) >= REPORT_ROW_CAP:
        payload["capped"] = True
        payload["hint"] = (
            f"Halo returned {len(rows):,} rows, which is its maximum: this report "
            "may hold more. Narrow it (date range, filters, fewer columns) to see "
            "everything, and note that a repeated run may return a different "
            "window if the underlying data grows."
        )
    elif len(rows) > limit:
        payload["hint"] = (
            f"Showing {limit} of {len(rows):,} rows; pass --limit {len(rows)} for all."
        )
    return payload


async def _run_report_sql(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    statement: str,
    limit: int,
    # per-query timeout is intentional (gateway deadline) - see _run_report
    timeout: float,  # NOSONAR
    profile: str,
) -> dict[str, Any]:
    """POST one ad-hoc statement, then shape the result (or the buried error).

    Both execution flags are required and their absence is silent: with only
    `_testonly` (or `_loadreportonly: false`) Halo answers 201 with
    `report.loaded: false`, no `load_error` and no rows - a dead-looking empty
    result. Sending both is the only confirmed working shape on 2.250.77.
    """
    body = [{"sql": statement, "_testonly": True, "_loadreportonly": True}]
    response, failure = await _execute_report_request(
        resource=resource,
        op=op,
        path=path,
        method="POST",
        profile=profile,
        timeout=timeout,
        json_body=body,
    )
    if failure is not None:
        return failure
    return _shape_adhoc_sql(response, resource=resource, op=op, path=path, limit=limit)


def _shape_adhoc_sql(
    response: Any,
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    limit: int,
) -> dict[str, Any]:
    """Shape a POST /Report execution response, surfacing load_error as failure.

    Observed on 2.250.77: the body is a one-element array; `available_columns[]`
    sits at the top level (id/name/data_type) and the rows live under
    `report.rows[]` as strings keyed by column name. A failed statement still
    answers 201 with `report.loaded: false` and `report.load_error` set, so
    nothing but this check separates "no rows" from "the SQL did not run".
    """
    payload: dict[str, Any] = {
        "ok": True,
        "resource": resource.name,
        "operation": op.name,
        "method": op.method,
        "endpoint": path,
    }
    body = response[0] if isinstance(response, list) and response else response
    if not isinstance(body, dict):
        payload.update(
            ok=False,
            category="validation",
            error=(
                "Unexpected response shape from Halo: POST /Report returns a "
                f"one-element array, got {type(response).__name__}"
            ),
        )
        return payload
    report = body.get("report")
    if not isinstance(report, dict):
        payload.update(
            ok=False,
            category="validation",
            error="Response has no 'report' object; Halo did not execute this statement",
        )
        return payload
    if report.get("load_error"):
        # Halo answers 201 for a failed statement; this is the only failure signal.
        payload.update(
            ok=False,
            category="validation",
            status_code=201,
            error=f"Halo could not execute this statement: {report['load_error']}",
            hint=(
                "Halo's SQL object names are not the REST resource names (invoices "
                "are INVOICEHEADER, not Invoice). Look names up in "
                "INFORMATION_SCHEMA.TABLES/COLUMNS, and use /* */ rather than -- "
                "for comments."
            ),
        )
        return payload
    if not report.get("loaded"):
        payload.update(
            ok=False,
            category="validation",
            error=(
                "Halo did not execute the statement (report.loaded=false with no "
                "load_error); both _testonly and _loadreportonly must be true"
            ),
        )
        return payload

    rows = report.get("rows")
    if not isinstance(rows, list):
        payload.update(
            ok=False,
            category="validation",
            error=f"Statement executed but 'report.rows' is {type(rows).__name__}, not a list",
        )
        return payload
    columns = [
        column["name"]
        for column in body.get("available_columns") or []
        if isinstance(column, dict) and column.get("name")
    ]
    if not columns and rows and isinstance(rows[0], dict):
        columns = list(rows[0].keys())
    payload.update(
        row_count=len(rows),
        count=min(limit, len(rows)),
        columns=columns,
        items=rows[:limit],
    )
    if len(rows) >= REPORT_ROW_CAP:
        payload["capped"] = True
        payload["hint"] = (
            f"Halo returned {len(rows):,} rows, which is its maximum: the statement "
            "may match more. Add TOP and narrower filters."
        )
    elif len(rows) > limit:
        payload["hint"] = (
            f"Showing {limit} of {len(rows):,} rows; pass --limit {len(rows)} for all."
        )
    return payload


def _report_sql_command(resource: HaloResource, op: ResourceOperation):
    """`halocli reports sql "SELECT ..."`: run ad-hoc SQL, fail on load_error."""

    def command(
        statement: Annotated[
            str,
            typer.Argument(help="One SELECT statement. Use TOP; Halo returns every row otherwise."),
        ],
        limit: Annotated[
            int,
            typer.Option(
                "--limit",
                help=(
                    "Rows to include in the output. Halo executes the statement and "
                    f"sends every row it has (up to {REPORT_ROW_CAP:,}), so a small "
                    "limit keeps the payload readable without a second request."
                ),
            ),
        ] = 50,
        timeout: Annotated[
            float,
            typer.Option(
                "--timeout",
                help=(
                    "Seconds to wait for Halo. Default 120 because Halo's gateway "
                    "answers 504 at roughly 60s on a heavy statement."
                ),
            ),
        ] = 120.0,
        profile: Annotated[str, typer.Option("--profile")] = "default",
        output: Annotated[str, typer.Option("--output", "-o")] = "json",
    ) -> None:
        if limit < 1:
            raise typer.BadParameter("--limit must be at least 1")
        if timeout <= 0:
            raise typer.BadParameter("--timeout must be greater than 0")
        try:
            cleaned = validate_halo_select(statement)
        except SQLGuardError as exc:
            raise typer.BadParameter(str(exc)) from exc
        path = _build_operation_path(op, [])
        result = _run(
            _run_report_sql(
                resource=resource,
                op=op,
                path=path,
                statement=cleaned,
                limit=limit,
                timeout=timeout,
                profile=profile,
            )
        )
        if not result.get("ok"):
            # Halo answers 201 for a failed statement, so this is the only place
            # it can surface. Keep stdout clean for `> results.json` callers,
            # matching `reports run`.
            render_error(result)
            raise typer.Exit(1)
        render(result, output=output, table_fields=tuple(result.get("columns") or ()))

    return command


def _report_clone_command(resource: HaloResource, op: ResourceOperation):
    """`halocli reports clone <id> --name ...`: copy a report to a new record."""

    def command(
        source: Annotated[str, typer.Argument(help="ID of the report to copy.")],
        name: Annotated[str, typer.Option("--name", help="Name for the new report.")],
        profile: Annotated[str, typer.Option("--profile")] = "default",
        output: Annotated[str, typer.Option("--output", "-o")] = "json",
        apply: Annotated[
            bool, typer.Option("--apply", help="Execute the write (requires --yes).")
        ] = False,  # noqa: A002
        yes: Annotated[
            bool, typer.Option("--yes", help="Confirm the write (requires --apply).")
        ] = False,
    ) -> None:
        if not name.strip():
            raise typer.BadParameter("--name must not be empty")
        path = _build_operation_path(op, [])
        execute = _resolve_apply(apply, yes)
        if not execute:
            # Preview is zero-network by design: the body is derived from the
            # source at apply time, so nothing can be shown yet and no profile
            # is needed to describe the plan.
            render(
                {
                    "ok": True,
                    "apply": False,
                    "resource": resource.name,
                    "operation": op.name,
                    "method": op.method,
                    "endpoint": path,
                    "preview": {
                        "source_id": source,
                        "name": name,
                        "stripped_fields": sorted(REPORT_IDENTITY_FIELDS),
                        "steps": [
                            f"GET {path}/{source} (read the source report)",
                            "drop identity fields so Halo creates a new record",
                            f"set name to {name!r}",
                            f"POST {path} with a one-element array body",
                            "read the new record back to verify it",
                            "re-read the source to verify it is unchanged",
                        ],
                    },
                    "verification": op.verification,
                },
                output=output,
            )
            return

        result = _run(
            _run_report_clone(
                resource=resource,
                op=op,
                path=path,
                source=source,
                name=name,
                profile=profile,
            )
        )
        # Write payloads render to stdout even when they fail, matching
        # _finish_write: the failure above can carry the *new* report id, and
        # losing that to a stderr redirect is what invites a duplicate clone.
        render(result, output=output)
        if not result.get("ok"):
            raise typer.Exit(1)

    return command


async def _run_report_clone(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    source: str,
    name: str,
    profile: str,
) -> dict[str, Any]:
    """GET source -> POST an identity-stripped copy -> verify both sides.

    Verification reads back rather than trusting the POST's status code: a 201
    that silently updated the source would otherwise look identical to a clone.
    """
    halo_profile = load_profile(profile)
    source_path = f"{path}/{quote(source, safe='')}"
    payload: dict[str, Any] = {
        "ok": True,
        "apply": True,
        "resource": resource.name,
        "operation": op.name,
        "method": op.method,
        "endpoint": path,
        "source_id": source,
        "name": name,
    }

    async with HaloClient(halo_profile, profile_name=profile) as client:
        before = await client.request("GET", source_path)
        if not isinstance(before, dict):
            payload.update(
                ok=False,
                category="validation",
                error=f"GET {source_path} did not return a report object",
            )
            return payload

        copy = {k: v for k, v in before.items() if k not in REPORT_IDENTITY_FIELDS}
        copy["name"] = name
        # Halo deserializes AnalyzerProfile[] here: an object returns 400 and a
        # missing JSON content type returns 415 (both hit while building this).
        created = await client.request("POST", path, json_body=[copy])
        if isinstance(created, list):
            created = created[0] if created else {}
        if not isinstance(created, dict) or created.get("id") is None:
            payload.update(
                ok=False,
                category="validation",
                error="POST did not return the created report (no id)",
                hint=(
                    "Halo answered without returning the new record, so a copy "
                    "may still exist under a different id. List reports and "
                    "check before retrying -- retrying creates a second copy."
                ),
            )
            return payload

        new_id = str(created["id"])
        # The copy exists from this point on. If a verification read fails, the
        # operator still needs its id: a generic error that omits it invites a
        # retry, and a retry creates a *second* copy. Catch and report instead
        # of letting _run render a bare exception.
        try:
            after_source = await client.request("GET", source_path)
            verified = await client.request("GET", f"{path}/{quote(new_id, safe='')}")
        except Exception as exc:  # noqa: BLE001
            err = exc if isinstance(exc, HaloCLIError) else classify_error(exc)
            payload.update(
                id=created["id"],
                ok=False,
                category=err.category,
                status_code=err.status_code,
                error=str(exc) or str(err),
                verification="skipped",
                hint=(
                    f"The copy WAS created (id {created['id']}), but the "
                    "verification reads failed, so its state is unverified. "
                    "Inspect it before retrying -- retrying creates a second copy."
                ),
            )
            diagnostic = diagnose_permission_failure(err)
            if diagnostic:
                payload["diagnostic"] = diagnostic
            return payload

    payload["id"] = created["id"]
    payload["new_guid_differs"] = (
        isinstance(after_source, dict)
        and isinstance(verified, dict)
        and verified.get("guid") != after_source.get("guid")
    )
    changed = []
    if isinstance(after_source, dict):
        changed = [f for f in REPORT_SOURCE_FIELDS if after_source.get(f) != before.get(f)]
    else:
        changed = ["<source re-read failed>"]
    payload["source_unchanged"] = not changed
    if changed:
        payload["source_changed_fields"] = changed
    copied_sql = isinstance(verified, dict) and verified.get("sql") == before.get("sql")
    payload["sql_copied"] = copied_sql
    payload["applied_name"] = isinstance(verified, dict) and verified.get("name") == name

    if not payload["source_unchanged"] or not copied_sql or not payload["applied_name"]:
        payload.update(
            ok=False,
            category="validation",
            error="Clone verification failed; inspect the flags before trusting this result",
        )
    return payload


_OPERATION_HANDLERS = {
    "report_run": _report_run_command,
    "report_sql": _report_sql_command,
    "report_clone": _report_clone_command,
}


def _resource_command(resource: HaloResource):
    resource_app = typer.Typer(help=f"{resource.name.title()} commands.")

    @resource_app.command("list")
    def list_command(
        profile: Annotated[str, typer.Option("--profile")] = "default",
        output: Annotated[str, typer.Option("--output", "-o")] = "json",
        open_only: Annotated[bool, typer.Option("--open")] = False,
        page_size: Annotated[int, typer.Option("--page-size")] = 100,
        max_pages: Annotated[int | None, typer.Option("--max-pages")] = None,
        max_records: Annotated[int | None, typer.Option("--max-records")] = None,
        fetch_all: Annotated[
            bool,
            typer.Option(
                "--all",
                help="Fetch every record. Without it, results stop at 500 records "
                "(reporting truncation) so a large tenant cannot make `list` hang.",
            ),
        ] = False,
        param: Annotated[list[str] | None, typer.Option("--param")] = None,
        no_labels: Annotated[
            bool,
            typer.Option(
                "--no-labels",
                help="Skip resolving foreign-key ids to tenant labels "
                "(status_id stays bare; a few extra lookup reads are skipped).",
            ),
        ] = False,
    ) -> None:
        if fetch_all and (max_records is not None or max_pages is not None):
            raise typer.BadParameter("--all cannot be combined with --max-records/--max-pages.")
        _run(
            _list_resource(
                resource=resource,
                profile=profile,
                output=output,
                open_only=open_only,
                page_size=page_size,
                max_pages=max_pages,
                max_records=max_records,
                fetch_all=fetch_all,
                params=_parse_params(param or []),
                no_labels=no_labels,
            )
        )

    if resource.supports_get:

        @resource_app.command("get")
        def get_command(
            item_id: str,
            profile: Annotated[str, typer.Option("--profile")] = "default",
            output: Annotated[str, typer.Option("--output", "-o")] = "json",
            no_labels: Annotated[
                bool,
                typer.Option(
                    "--no-labels",
                    help="Skip resolving foreign-key ids to tenant labels.",
                ),
            ] = False,
        ) -> None:
            _run(
                _get_resource(
                    resource=resource,
                    item_id=item_id,
                    profile=profile,
                    output=output,
                    no_labels=no_labels,
                )
            )

    if resource.supports_create:

        @resource_app.command("create")
        def create_command(
            data: Annotated[
                str, typer.Option("--data", help="JSON file path or inline JSON object.")
            ],
            profile: Annotated[str, typer.Option("--profile")] = "default",
            output: Annotated[str, typer.Option("--output", "-o")] = "json",
            apply: Annotated[
                bool, typer.Option("--apply", help="Execute the write (requires --yes).")
            ] = False,  # noqa: A002
            yes: Annotated[
                bool, typer.Option("--yes", help="Confirm the write (requires --apply).")
            ] = False,
        ) -> None:
            execute = _resolve_apply(apply, yes)
            payload = _require_payload(_load_data_argument(data))
            result = _run(
                _write_resource(
                    resource=resource,
                    payload=payload,
                    update=False,
                    profile=profile,
                    apply=execute,
                )
            )
            _finish_write(result, output=output)

    if resource.supports_update:

        @resource_app.command("update")
        def update_command(
            item_id: str,
            data: Annotated[
                str, typer.Option("--data", help="JSON file path or inline JSON object.")
            ],
            profile: Annotated[str, typer.Option("--profile")] = "default",
            output: Annotated[str, typer.Option("--output", "-o")] = "json",
            apply: Annotated[
                bool, typer.Option("--apply", help="Execute the write (requires --yes).")
            ] = False,  # noqa: A002
            yes: Annotated[
                bool, typer.Option("--yes", help="Confirm the write (requires --apply).")
            ] = False,
        ) -> None:
            execute = _resolve_apply(apply, yes)
            payload = dict(_require_payload(_load_data_argument(data)))
            payload["id"] = int(item_id) if item_id.isdigit() else item_id
            result = _run(
                _write_resource(
                    resource=resource,
                    payload=payload,
                    update=True,
                    profile=profile,
                    apply=execute,
                )
            )
            _finish_write(result, output=output)

    if resource.supports_delete:

        @resource_app.command("delete")
        def delete_command(
            item_id: str,
            param: Annotated[
                list[str] | None,
                typer.Option(
                    "--param",
                    help="Query parameter as key=value (repeatable); "
                    "`actions delete` requires ticket_id=<id>.",
                ),
            ] = None,
            profile: Annotated[str, typer.Option("--profile")] = "default",
            output: Annotated[str, typer.Option("--output", "-o")] = "json",
            apply: Annotated[
                bool, typer.Option("--apply", help="Execute the delete (requires --yes).")
            ] = False,  # noqa: A002
            yes: Annotated[
                bool, typer.Option("--yes", help="Confirm the delete (requires --apply).")
            ] = False,
        ) -> None:
            execute = _resolve_apply(apply, yes)
            result = _run(
                _delete_command(
                    resource=resource,
                    item_id=item_id,
                    params=_parse_params(param or []),
                    profile=profile,
                    apply=execute,
                )
            )
            _finish_write(result, output=output)

    for operation in resource.operations:
        # A declared handler means the generic dispatcher cannot express this
        # operation; an unknown name is a config error, not a licence to fall
        # back to generic behaviour that would silently do the wrong thing.
        handler = _OPERATION_HANDLERS.get(operation.handler)
        if operation.handler and handler is None:
            raise ValueError(
                f"operation {resource.name}.{operation.name} names unknown handler "
                f"{operation.handler!r} (known: {sorted(_OPERATION_HANDLERS)})"
            )
        callback = (
            handler(resource, operation) if handler else _operation_command(resource, operation)
        )
        resource_app.command(operation.name, help=_operation_help(operation))(callback)

    if resource.name == "tickets":

        @resource_app.command("close")
        def close_command(
            ticket_ids: Annotated[
                list[str], typer.Argument(help="One or more ticket ids to close.")
            ],
            note: Annotated[
                str, typer.Option("--note", help="Closure note recorded on the action.")
            ] = "",
            outcome: Annotated[
                str,
                typer.Option(
                    "--outcome",
                    help="Halo outcome that closes the ticket (its newstatus must be a closed status).",
                ),
            ] = CLOSING_OUTCOME,
            profile: Annotated[str, typer.Option("--profile")] = "default",
            output: Annotated[str, typer.Option("--output", "-o")] = "json",
            apply: Annotated[  # noqa: A002
                bool, typer.Option("--apply", help="Execute the closures (requires --yes).")
            ] = False,
            yes: Annotated[
                bool, typer.Option("--yes", help="Confirm the closures (requires --apply).")
            ] = False,
            notify_user: Annotated[
                bool,
                typer.Option(
                    "--notify-user",
                    help="Let the outcome email the end user (default: internal closure).",
                ),
            ] = False,
        ) -> None:
            """Close tickets through a Halo action/outcome, never a bare status write.

            Halo's own flows close a ticket by submitting an action whose outcome
            carries the new status, which is what records the closure note, the
            agent, and the audit trail. Writing `status_id` directly skips all of
            that, so this command is the supported path: it builds the action
            payload, proves the outcome actually closes before sending anything,
            and reports one result per ticket.
            """
            ids = _parse_ticket_ids(ticket_ids)
            execute = _resolve_apply(apply, yes)
            result = _run(
                _close_tickets(
                    ids=ids,
                    note=note,
                    outcome_name=outcome,
                    profile=profile,
                    output=output,
                    apply=execute,
                    notify_user=notify_user,
                )
            )
            if isinstance(result, dict) and result.get("ok") is False:
                raise typer.Exit(1)

    return resource_app


CLOSING_OUTCOME = "Resolved"


def _parse_ticket_ids(raw: list[str]) -> list[int]:
    ids: list[int] = []
    for value in raw:
        for token in str(value).split(","):
            token = token.strip()
            if not token:
                continue
            if not token.isdigit():
                raise typer.BadParameter(f"ticket id must be numeric, got {token!r}")
            ticket_id = int(token)
            if ticket_id not in ids:
                ids.append(ticket_id)
    if not ids:
        raise typer.BadParameter("at least one ticket id is required")
    return ids


async def _resolve_closing_outcome(client, outcome_name: str) -> tuple[int, str, str]:
    """Return (outcome row, status name) after proving the outcome closes a ticket.

    Refuses when the outcome does not exist or its ``newstatus`` is not one of the
    tenant's closed statuses: a "close" that leaves the ticket open is the exact
    failure this command exists to prevent.
    """
    outcomes = normalize_halo_result(await client.raw("GET", "/Outcome"))
    rows = (
        outcomes
        if isinstance(outcomes, list)
        else outcomes.get("outcomes") or outcomes.get("items") or []
    )
    wanted = outcome_name.strip().casefold()
    match = next(
        (row for row in rows if str(row.get("outcome") or "").strip().casefold() == wanted), None
    )
    if match is None:
        available = sorted({str(row.get("outcome")) for row in rows if row.get("outcome")})
        raise ValueError(
            f"no outcome named {outcome_name!r}; available: " + ", ".join(available[:15])
        )
    new_status = match.get("newstatus")
    if str(new_status or "") in {"", "0"}:
        raise ValueError(
            f"outcome {outcome_name!r} does not set a new status, so it cannot close a ticket"
        )
    statuses = normalize_halo_result(await client.raw("GET", "/Status"))
    status_rows = (
        statuses
        if isinstance(statuses, list)
        else statuses.get("statuses") or statuses.get("items") or []
    )
    status_name = next(
        (str(row.get("name")) for row in status_rows if str(row.get("id")) == str(new_status)),
        None,
    )
    if status_name is None:
        raise ValueError(f"outcome {outcome_name!r} points at unknown status id {new_status}")
    if status_name.strip().casefold() not in DEFAULT_CLOSED_STATUSES:
        raise ValueError(
            f"outcome {outcome_name!r} sets status {status_name!r}, which is not a closed "
            "status; pick an outcome that closes (e.g. 'Resolved')"
        )
    outcome_id = match.get("id")
    if not isinstance(outcome_id, int):
        raise ValueError(f"outcome {outcome_name!r} has no numeric id; cannot submit it")
    return outcome_id, str(new_status), status_name


async def _close_tickets(
    *,
    ids: list[int],
    note: str,
    outcome_name: str,
    profile: str,
    output: str,
    apply: bool,
    notify_user: bool = False,
) -> dict:
    if not apply:
        payload = {
            "ok": True,
            "apply": False,
            "outcome": outcome_name,
            "count": len(ids),
            "operations": [
                {
                    "method": "POST",
                    "path": "/Actions",
                    "body": [
                        {
                            "ticket_id": ticket_id,
                            "outcome_id": f"<id of {outcome_name!r}, resolved on apply>",
                            "sendemail": bool(notify_user),
                            "note": note.strip() or f"Closed via {outcome_name}.",
                        }
                    ],
                }
                for ticket_id in ids
            ],
            "hint": (
                "Preview only - zero network calls. Apply resolves the outcome's numeric id "
                "(Halo ignores a plain 'outcome' label and leaves the ticket open), skips "
                "tickets already closed, and re-reads each ticket afterwards to prove the "
                "closure landed."
            ),
        }
        render(payload, output=output)
        return payload

    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        outcome_id, status_id, status_name = await _resolve_closing_outcome(client, outcome_name)
        results: list[dict] = []
        for ticket_id in ids:
            entry: dict = {"ticket_id": ticket_id}
            try:
                before = normalize_halo_result(await client.raw("GET", f"/Tickets/{ticket_id}"))
                before_row = before[0] if isinstance(before, list) and before else before
                current_status = (
                    before_row.get("status_id") if isinstance(before_row, dict) else None
                )
            except Exception as exc:  # noqa: BLE001 - report, never mask
                entry.update(ok=False, category="read_failed", error=str(exc))
                results.append(entry)
                continue
            if str(current_status) == str(status_id):
                entry.update(ok=True, skipped="already closed")
                results.append(entry)
                continue
            body = [
                {
                    "ticket_id": ticket_id,
                    "outcome_id": outcome_id,
                    "outcome": outcome_name,
                    "sendemail": bool(notify_user),
                    "note": note.strip() or f"Closed via {outcome_name}.",
                    "hiddenfromuser": not notify_user,
                }
            ]
            try:
                await client.raw("POST", "/Actions", body=body)
            except Exception as exc:  # noqa: BLE001
                entry.update(ok=False, category=getattr(exc, "category", "unknown"), error=str(exc))
                results.append(entry)
                continue
            # Verify the effect: an action labelled with the outcome is not proof.
            try:
                after = normalize_halo_result(await client.raw("GET", f"/Tickets/{ticket_id}"))
                after_row = after[0] if isinstance(after, list) and after else after
                landed = isinstance(after_row, dict) and str(after_row.get("status_id")) == str(
                    status_id
                )
            except Exception as exc:  # noqa: BLE001
                entry.update(ok=False, category="verify_failed", error=str(exc))
                results.append(entry)
                continue
            entry.update(ok=landed, verified=landed, status_id=status_id, status_name=status_name)
            if not landed:
                entry.update(
                    error=(
                        f"action posted but ticket is still status {after_row.get('status_id')!r}; "
                        f"expected {status_id!r} ({status_name})"
                    )
                )
            results.append(entry)
    failed = [r for r in results if not r.get("ok")]
    payload = {
        "ok": not failed,
        "apply": True,
        "outcome": outcome_name,
        "outcome_id": outcome_id,
        "closed_status": status_name,
        "status_source": "outcome",
        "count": len(results),
        "closed": sum(1 for r in results if r.get("verified")),
        "skipped": sum(1 for r in results if r.get("skipped")),
        "failed": len(failed),
        "results": results,
    }
    render(payload, output=output)
    # Do not raise here: _run() turns a SystemExit into a second error payload, so
    # a failed close printed the report AND a bogus {"error": "1"}. The command
    # decides the exit code once, after this renders.
    return payload


for _resource in RESOURCES:
    app.add_typer(_resource_command(_resource), name=_resource.name)


# The validator prefixes array-element problems with `body[N]: `; that prefix is
# code-generated, so stripping exactly it (and nothing caller-shaped) before the
# startswith check keeps path text containing "warning: " from downgrading an
# unknown-endpoint diagnostic to advisory (CodeRabbit review, PR #29).
_SPEC_BODY_PREFIX = re.compile(r"^body\[\d+\]: ")


def _split_spec_problems(problems: list[str]) -> tuple[list[str], list[str]]:
    """Split validator problems into ``(warnings, fatal)``.

    Array-body problems arrive path-prefixed (``body[0]: warning: ...``) while
    dict-body problems do not, so classification strips the validator's own
    ``body[N]: `` prefix before the ``warning: `` startswith check. A bare
    substring search would let a caller-crafted *path* containing "warning: "
    silence an unknown-endpoint refusal (CodeRabbit review, PR #29); the old
    startswith-only version refused every array-body warning instead, breaking
    the documented spec_warnings flow (issue #28).
    """

    def is_warning(problem: str) -> bool:
        stripped = _SPEC_BODY_PREFIX.sub("", problem, count=1)
        return stripped.startswith("warning: ")

    warnings = [problem for problem in problems if is_warning(problem)]
    fatal = [problem for problem in problems if not is_warning(problem)]
    return warnings, fatal


@app.command()
def raw(
    method: str,
    path: str,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    param: Annotated[list[str] | None, typer.Option("--param")] = None,
    data: Annotated[str | None, typer.Option("--data")] = None,
    apply: Annotated[bool, typer.Option("--apply")] = False,  # noqa: A002
    yes: Annotated[bool, typer.Option("--yes")] = False,
    validate: Annotated[
        bool,
        typer.Option(
            "--validate/--no-validate",
            help="Check method/path/body against the vendored Halo OpenAPI spec (default on).",
        ),
    ] = True,
) -> None:
    """Send a spec-validated request to Halo; writes require --apply --yes."""
    method = method.upper()
    if method in {"POST", "PUT", "PATCH", "DELETE"} and not (apply and yes):
        raise typer.BadParameter(f"Refusing {method} {path} without --apply --yes.")
    body = _load_data_argument(data)
    warnings: list[str] = []
    if validate:
        problems = validate_schema_request(method, path, body)
        warnings, fatal = _split_spec_problems(problems)
        if fatal:
            render_error(
                {
                    "ok": False,
                    "category": "validation",
                    "status_code": None,
                    "error": f"Refusing {method} {path}: spec validation failed.",
                    "problems": fatal,
                    "diagnostic": (
                        "Fix the request, or pass --no-validate to bypass the vendored "
                        "OpenAPI spec check."
                    ),
                }
            )
            raise typer.Exit(1)
    _run(
        _raw(
            profile=profile,
            output=output,
            method=method,
            path=path,
            params=_parse_params(param or []),
            body=body,
            spec_warnings=warnings,
        )
    )


# --------------------------------------------------------------------- bulk


@app.command()
def bulk(
    file: Annotated[str, typer.Option("--file", help="JSONL plan: one operation per line.")],
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    apply: Annotated[  # noqa: A002
        bool, typer.Option("--apply", help="Execute the plan (requires --yes).")
    ] = False,
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm execution (requires --apply).")
    ] = False,
    continue_on_error: Annotated[
        bool,
        typer.Option("--continue-on-error", help="Keep applying after a failed operation."),
    ] = False,
    limit: Annotated[
        int, typer.Option("--limit", min=1, help="Operations shown in the preview.")
    ] = BULK_PREVIEW_LIMIT,
    validate: Annotated[
        bool,
        typer.Option(
            "--validate/--no-validate",
            help="Check write operations against the vendored spec (default on).",
        ),
    ] = True,
) -> None:
    """Preview, then apply, a bounded JSONL plan of REST operations.

    Preview is the default and performs zero network calls. Execution requires both
    --apply and --yes, runs sequentially, and stops at the first failure unless
    --continue-on-error is passed.
    """
    try:
        plan_text = Path(file).read_text(encoding="utf-8")
    except OSError as exc:
        _local_error(exc, "validation")
        return
    try:
        items = parse_jsonl(plan_text, source=file)
    except BulkError as exc:
        _local_error(exc, "validation")
        return
    # Validation runs before the preview, not just before the apply: a plan that
    # would die halfway through a run must die here, where nothing has been sent.
    # This is what would have caught an object body on POST /Actions and a ticket
    # missing category_1, both of which previewed clean and failed on the wire.
    problems = plan_problems(items) if validate else []
    if problems:
        render_error(
            {
                "ok": False,
                "category": "validation",
                "status_code": None,
                "error": "Refusing the plan: operations would fail on the wire.",
                "problems": problems,
                "diagnostic": (
                    "Fix the plan, or pass --no-validate to bypass the vendored "
                    "OpenAPI spec check and the house field rules."
                ),
            }
        )
        raise typer.Exit(1)
    if apply and not yes:
        # Structured refusal rather than a usage panel: the panel is truncated to the
        # terminal width and drops the reason, which made the guard untestable across
        # platforms and hid the explanation from the operator.
        _local_error(
            ValueError(f"Refusing to apply {len(items)} operations without --yes."),
            "validation",
        )
        return
    if not apply:
        render(preview_plan(items, source=file, limit=limit), output=output)
        return
    _run(
        _bulk_apply(
            profile=profile,
            output=output,
            items=items,
            continue_on_error=continue_on_error,
        )
    )


async def _bulk_apply(
    *,
    profile: str,
    output: str,
    items: list,
    continue_on_error: bool,
) -> dict:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        payload = await execute_plan(client, items, continue_on_error=continue_on_error)
    render(payload, output=output)
    if not payload["ok"]:
        raise typer.Exit(1)
    return payload


# --------------------------------------------------------- backend monitoring
# Read-only triage over Halo's Backend Service Monitoring tabs. Each tab has a
# different envelope and failure mode; the snapshot degrades per stream instead
# of failing the whole read. Resend/retry/reprocess stay on `raw`: the vendored
# spec documents no payload for them, so a first-class command would guess.


def _monitoring_window(value: str):
    try:
        return parse_since(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _monitoring_streams(names: list[str] | None) -> list[str] | None:
    if not names:
        return None
    unknown = sorted({name for name in names if name not in STREAM_BY_NAME})
    if unknown:
        choices = ", ".join(STREAM_BY_NAME)
        raise typer.BadParameter(f"unknown stream(s): {', '.join(unknown)}; choose from {choices}")
    return names


def _monitoring_limit(value: int) -> int:
    if value < 1 or value > 500:
        raise typer.BadParameter("--limit must be between 1 and 500")
    return value


async def _run_monitoring_snapshot(
    *,
    profile: str,
    output: str,
    since: str,
    limit: int,
    streams: list[str] | None,
    queue_threshold: int,
    triage_only: bool,
) -> dict:
    window = _monitoring_window(since)
    selected = _monitoring_streams(streams)
    safe_limit = _monitoring_limit(limit)
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        snapshot = await collect_snapshot(
            client,
            since=window,
            limit=safe_limit,
            streams=selected,
            queue_threshold=max(0, queue_threshold),
        )
    payload = issues_only(snapshot) if triage_only else snapshot
    render(payload, output=output)
    return payload


async def _run_monitoring_document(*, profile: str, output: str, path: str, key: str) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        body = await client.request("GET", path)
    render({"ok": True, key: normalize_halo_result(body)}, output=output)


@monitoring_app.command("snapshot")
def monitoring_snapshot(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    since: Annotated[
        str,
        typer.Option("--since", help="Window for timestamped rows: 90m, 24h, 7d, or all."),
    ] = "24h",
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum rows read per stream (1-500)."),
    ] = 200,
    stream: Annotated[
        list[str] | None,
        typer.Option("--stream", help="Only these streams (repeatable)."),
    ] = None,
    queue_threshold: Annotated[
        int,
        typer.Option("--queue-threshold", help="Pending-item count that counts as a backlog."),
    ] = 25,
) -> None:
    """Read every backend monitoring tab once and return ranked issues.

    Each stream is attempted independently. A tab that is missing on this Halo
    version is reported as unsupported instead of failing the others.
    """
    _run(
        _run_monitoring_snapshot(
            profile=profile,
            output=output,
            since=since,
            limit=limit,
            streams=stream,
            queue_threshold=queue_threshold,
            triage_only=False,
        )
    )


@monitoring_app.command("issues")
def monitoring_issues(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    since: Annotated[
        str,
        typer.Option("--since", help="Window for timestamped rows: 90m, 24h, 7d, or all."),
    ] = "24h",
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum rows read per stream (1-500)."),
    ] = 200,
    stream: Annotated[
        list[str] | None,
        typer.Option("--stream", help="Only these streams (repeatable)."),
    ] = None,
    queue_threshold: Annotated[
        int,
        typer.Option("--queue-threshold", help="Pending-item count that counts as a backlog."),
    ] = 25,
    fail_on_issue: Annotated[
        bool,
        typer.Option(
            "--fail-on-issue",
            help="Exit 2 when any issue is present (for cron/paging wrappers).",
        ),
    ] = False,
) -> None:
    """Return only the ranked issues (the alerting/paging surface)."""
    payload = _run(
        _run_monitoring_snapshot(
            profile=profile,
            output=output,
            since=since,
            limit=limit,
            streams=stream,
            queue_threshold=queue_threshold,
            triage_only=True,
        )
    )
    if fail_on_issue and payload.get("counts", {}).get("total", 0):
        raise typer.Exit(2)


@monitoring_app.command("health")
def monitoring_health(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Return Halo's worker/asyncio thread-pool document."""
    _run(_run_monitoring_document(profile=profile, output=output, path="/Health", key="health"))


@monitoring_app.command("queue")
def monitoring_queue(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Return the current task-scheduler queue document and its pending counts."""
    _run(
        _run_monitoring_document(
            profile=profile, output=output, path="/TaskSchedule", key="task_schedule"
        )
    )


# --------------------------------------------------------------------- mirror
# Offline mirror: bounded GET sync into local SQLite, then local-only reads
# (sql/standup/triage). No command below writes to Halo; the write contract
# is untouched. Evidence: mirror_evidence.json, scripts/mirror_evidence_probes.py.


def _mirror_path(db: str | None) -> Path:
    return Path(db) if db else default_mirror_path()


def _local_error(exc: Exception, category: str) -> None:
    render_error(
        {
            "ok": False,
            "category": category,
            "status_code": None,
            "error": str(exc),
            "diagnostic": "",
        }
    )
    raise typer.Exit(1) from exc


def _sync_progress(state: dict) -> None:
    message = f"sync {state['resource']}: {state['rows']} rows"
    if state.get("total") is not None:
        message += f" / {state['total']}"
    if state.get("truncated"):
        message += " [truncated]"
    if state.get("error"):
        message += f" [error: {state['error']}]"
    progress(message)


async def _sync(
    *,
    names: list[str],
    db_path: Path,
    max_records: int | None,
    labels: bool,
    profile: str,
    output: str,
) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        summary = await sync_resources(
            client,
            names,
            db_path=db_path,
            max_records=max_records,
            labels=labels,
            progress=_sync_progress,
        )
    summary["items"] = summary.pop("results")
    render(
        summary,
        output=output,
        table_fields=("resource", "rows", "total", "truncated", "error"),
    )


@app.command()
def sync(
    resource: Annotated[list[str] | None, typer.Option("--resource", "-r")] = None,
    all_resources: Annotated[
        bool, typer.Option("--all-resources", help="Sync every registry resource.")
    ] = False,
    fetch_all: Annotated[
        bool, typer.Option("--all", help="No per-resource record ceiling.")
    ] = False,
    max_records: Annotated[int | None, typer.Option("--max-records")] = None,
    db: Annotated[str | None, typer.Option("--db", help="Mirror database path.")] = None,
    no_labels: Annotated[
        bool, typer.Option("--no-labels", help="Skip sync-time label hydration.")
    ] = False,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Sync Halo resources into a local SQLite mirror (bounded reads only)."""
    if fetch_all and max_records is not None:
        raise typer.BadParameter("--all cannot be combined with --max-records.")
    if all_resources and resource:
        raise typer.BadParameter("--all-resources cannot be combined with --resource.")
    if resource:
        names = []
        for name in resource:
            try:
                get_resource(name)
            except KeyError as exc:
                raise typer.BadParameter(
                    f"Unknown resource {name!r}. See 'halocli catalog <query>'."
                ) from exc
            names.append(name)
    elif all_resources:
        names = [r.name for r in RESOURCES]
    else:
        names = list(CORE_SYNC_RESOURCES)
    # None must mean "the house default", never "unbounded": an explicit
    # pass-through of None here would page the whole tenant (137k tickets)
    # and hydrate every row. Only --all removes the ceiling.
    if fetch_all:
        effective_max: int | None = None
    elif max_records is not None:
        effective_max = max_records
    else:
        effective_max = DEFAULT_SYNC_LIMIT
    _run(
        _sync(
            names=names,
            db_path=_mirror_path(db),
            max_records=effective_max,
            labels=not no_labels,
            profile=profile,
            output=output,
        )
    )


@app.command()
def sql(
    query: str,
    db: Annotated[str | None, typer.Option("--db", help="Mirror database path.")] = None,
    limit: Annotated[int, typer.Option("--limit", min=1)] = 500,
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Run a read-only SELECT against the local mirror (never reaches Halo)."""
    try:
        cleaned = validate_select_only(query)
    except SQLGuardError as exc:
        _local_error(exc, "validation")
        return
    try:
        conn = open_existing(_mirror_path(db))
    except MirrorMissingError as exc:
        _local_error(exc, "not_found")
        return
    try:
        cursor = conn.execute(cleaned)
        columns = [d[0] for d in cursor.description] if cursor.description else []
        raw = cursor.fetchmany(limit + 1)
    finally:
        conn.close()
    truncated = len(raw) > limit
    items = [dict(row) for row in raw[:limit]]
    payload: dict = {
        "ok": True,
        "query": cleaned,
        "count": len(items),
        "columns": columns,
        "items": items,
    }
    if truncated:
        payload["truncated"] = True
        payload["hint"] = f"Stopped at {limit} rows; add LIMIT or raise --limit."
    render(payload, output=output, table_fields=tuple(columns))


@app.command()
def standup(
    since: Annotated[
        str, typer.Option("--since", help="Window: 24h, 7d, yesterday, ISO datetime.")
    ] = "24h",
    agent: Annotated[str | None, typer.Option("--agent", help="Filter by agent name.")] = None,
    closed_status: Annotated[
        list[str] | None,
        typer.Option("--closed-status", help="Status names counted as closed (repeatable)."),
    ] = None,
    db: Annotated[str | None, typer.Option("--db")] = None,
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Per-agent digest from the mirror: closed in window, open now, oldest open."""
    closed = tuple(closed_status) if closed_status else DEFAULT_CLOSED_STATUSES
    try:
        payload = run_standup(_mirror_path(db), since=since, agent=agent, closed_statuses=closed)[
            "standup"
        ]
    except (MirrorMissingError, OpsError) as exc:
        _local_error(exc, "not_found" if isinstance(exc, MirrorMissingError) else "validation")
        return
    payload["items"] = payload.pop("agents")
    render(
        payload,
        output=output,
        table_fields=("agent", "closed_in_window", "open_now", "oldest_open_days", "top_client"),
    )


@app.command()
def triage(
    stale_days: Annotated[int, typer.Option("--stale-days", min=1)] = 7,
    limit: Annotated[int, typer.Option("--limit", min=1)] = 20,
    agent: Annotated[str | None, typer.Option("--agent", help="Filter by agent name.")] = None,
    closed_status: Annotated[
        list[str] | None,
        typer.Option("--closed-status", help="Status names counted as closed (repeatable)."),
    ] = None,
    db: Annotated[str | None, typer.Option("--db")] = None,
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Open tickets needing attention, oldest first, from the mirror."""
    closed = tuple(closed_status) if closed_status else DEFAULT_CLOSED_STATUSES
    try:
        payload = run_triage(
            _mirror_path(db),
            stale_days=stale_days,
            limit=limit,
            agent=agent,
            closed_statuses=closed,
        )["triage"]
    except (MirrorMissingError, OpsError) as exc:
        _local_error(exc, "not_found" if isinstance(exc, MirrorMissingError) else "validation")
        return
    render(
        payload,
        output=output,
        table_fields=("id", "age_days", "stale", "status", "agent", "client", "subject"),
    )


@app.command()
def catalog(
    query: str,
    limit: Annotated[
        int, typer.Option("--limit", min=1, max=MAX_SEARCH_LIMIT)
    ] = DEFAULT_SEARCH_LIMIT,
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Discover Halo resources and OpenAPI operations offline (no tenant calls)."""
    results = search_catalog(query, limit)
    render(
        {
            "ok": True,
            "query": query,
            "count": len(results),
            "results": results,
            "hint": (
                "Pass a result's endpoint to `halocli raw <METHOD> <path>` "
                "(writes need --apply --yes)."
            ),
        },
        output=output,
    )


@app.command()
def search(
    terms: Annotated[
        list[str],
        typer.Argument(
            metavar="TERM",
            help=(
                "One free-text term to find across tickets, articles, clients, "
                "users, assets and services."
            ),
        ),
    ],
    count_per_entity: Annotated[
        int,
        typer.Option(
            "--count-per-entity",
            min=1,
            max=100,
            help="Per-entity cap sent to Halo (the server default is about 5).",
        ),
    ] = 5,
    limit: Annotated[
        int,
        typer.Option(
            "--limit",
            min=1,
            help=(
                "Rows to include in the output. Halo still returns every "
                "entity's matches (observed up to ~160 KB at 50 per entity), "
                "so a small limit keeps the payload readable."
            ),
        ),
    ] = 20,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    """Search the live Halo tenant across tickets, articles, clients, users, assets and services."""
    # 1.0.0 breaking rename: this name used to mean offline catalog discovery.
    # Old multi-word invocations cannot be a live-search term, so fail loudly
    # with the migration path instead of silently querying the tenant.
    if len(terms) != 1:
        raise typer.BadParameter(
            "search now queries the LIVE Halo tenant with a single term; offline "
            "catalog discovery moved to `halocli catalog` (formerly `halocli search`)."
        )
    term = terms[0].strip()
    if not term:
        raise typer.BadParameter("search term must be non-empty")

    result = _run(
        _run_search_live(
            term=term,
            count_per_entity=count_per_entity,
            limit=limit,
            profile=profile,
        )
    )
    if not result.get("ok"):
        render_error(result)
        raise typer.Exit(1)
    render(
        result,
        output=output,
        table_fields=("use", "id", "name", "summary", "client_name"),
    )


async def _run_search_live(
    *,
    term: str,
    count_per_entity: int,
    limit: int,
    profile: str,
) -> dict[str, Any]:
    """GET /Search and shape the bare array by the `use` discriminator."""
    halo_profile = load_profile(profile)
    path = "/Search"
    params = {"search": term, "count_per_entity": str(count_per_entity)}
    try:
        async with HaloClient(halo_profile, profile_name=profile) as client:
            body = await client.request("GET", path, params=params)
    except HaloCLIError as exc:
        return {
            "ok": False,
            "command": "search",
            "method": "GET",
            "endpoint": path,
            "category": exc.category,
            "status_code": exc.status_code,
            "error": str(exc) or type(exc).__name__,
            "diagnostic": diagnose_permission_failure(exc),
        }
    except Exception as exc:  # httpx timeouts stringify to ""
        err = classify_error(exc)
        return {
            "ok": False,
            "command": "search",
            "method": "GET",
            "endpoint": path,
            "category": err.category,
            "status_code": err.status_code,
            "error": str(exc) or str(err),
        }

    payload: dict[str, Any] = {
        "ok": True,
        "command": "search",
        "method": "GET",
        "endpoint": path,
        "query": term,
        "count_per_entity": count_per_entity,
    }
    if not isinstance(body, list):
        # The spec declares no response schema for /Search; this is the shape
        # the tenant has always answered with, so a deviation is a failure.
        payload.update(
            ok=False,
            category="validation",
            error=(
                f"Unexpected response shape from Halo: expected an array, got {type(body).__name__}"
            ),
        )
        return payload

    # `use` is the stable entity key (`table` is absent on service rows).
    entity_counts: dict[str, int] = {}
    for item in body:
        if isinstance(item, dict):
            key = str(item.get("use") or "unknown")
            entity_counts[key] = entity_counts.get(key, 0) + 1
    payload.update(
        row_count=len(body),
        count=min(limit, len(body)),
        entity_counts=entity_counts,
        items=body[:limit],
    )
    if len(body) > limit:
        payload["hint"] = (
            f"Showing {limit} of {len(body)} matches; pass --limit {len(body)} for all."
        )
    elif not body:
        payload["hint"] = "No matches. Broaden the term or check the spelling."
    return payload


@app.command()
def serve(
    host: Annotated[
        str, typer.Option("--host", help="Bind address for stdio (ignored; reserved).")
    ] = "stdio",
    profile: Annotated[
        str,
        typer.Option(
            "--profile", help="Default HaloCLI profile for tool calls (per-call args still win)."
        ),
    ] = "default",
    db: Annotated[
        str | None,
        typer.Option("--db", help="Mirror database used by the halo_sql tool."),
    ] = None,
) -> None:
    """Run the code-mode MCP server on stdin/stdout (newline-delimited JSON-RPC 2.0)."""
    from halocli import mcp_server

    del host  # reserved so future transports can be added without breaking callers
    mcp_server.main(default_profile=profile, db_path=db)


@todo_app.command("import-ms")
def todo_import_ms(
    source_json: Annotated[str | None, typer.Option("--source-json")] = None,
    list_name: Annotated[str | None, typer.Option("--list")] = None,
    include_completed: Annotated[bool, typer.Option("--include-completed")] = False,
    max_records: Annotated[int | None, typer.Option("--max-records")] = 50,
    apply: Annotated[bool, typer.Option("--apply", help="Create Halo Todo records.")] = False,  # noqa: A002
    complete_source: Annotated[
        bool,
        typer.Option(
            "--complete-source",
            help="Mark each Microsoft To Do task complete after a successful Halo import.",
        ),
    ] = False,
    profile: Annotated[
        str, typer.Option("--profile", help="Halo profile used when --apply is set.")
    ] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    if complete_source and not apply:
        raise typer.BadParameter("--complete-source requires --apply.")
    if apply and source_json:
        raise typer.BadParameter("--apply cannot complete or mutate a --source-json import.")
    graph_scopes = ["Tasks.Read", "Tasks.ReadWrite"] if complete_source else ["Tasks.Read"]
    repository = (
        JsonMicrosoftTodoRepository(source_json)
        if source_json
        else GraphMicrosoftTodoRepository.from_shared_auth(scopes=graph_scopes)
    )
    if apply:
        _run(
            _todo_import_ms_apply(
                repository=repository,
                profile=profile,
                list_name=list_name,
                include_completed=include_completed,
                max_records=max_records,
                complete_source=complete_source,
                output=output,
            )
        )
        return
    previews = preview_import(
        repository,
        list_name=list_name,
        include_completed=include_completed,
        max_records=max_records,
    )
    render({"source": "microsoft.todo", "count": len(previews), "items": previews}, output=output)


@todo_app.command("add")
def todo_add(
    title: str,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
    description: Annotated[str, typer.Option("--description", "--body")] = "",
    owner: Annotated[int | None, typer.Option("--owner")] = None,
    due: Annotated[str | None, typer.Option("--due")] = None,
    tag: Annotated[list[str] | None, typer.Option("--tag")] = None,
    apply: Annotated[
        bool, typer.Option("--apply", help="Execute the write (requires --yes).")
    ] = False,  # noqa: A002
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm the write (requires --apply).")
    ] = False,
) -> None:
    # Preview-first like every other write surface (README contract); this
    # command used to fire unconditionally, which contradicted it.
    execute = _resolve_apply(apply, yes)
    _run(
        _todo_add(
            title=title,
            profile=profile,
            output=output,
            description=description,
            owner=owner,
            due=date.fromisoformat(due) if due else None,
            tags=tag or [],
            execute=execute,
        )
    )


@todo_app.command("list")
def todo_list(
    status: Annotated[
        str,
        typer.Option("--status", help="'open' (default; complete_status != 0), 'done', or 'all'."),
    ] = "open",
    mine: Annotated[bool, typer.Option("--mine", help="Only my todos (the acting agent).")] = False,
    client_id: Annotated[int | None, typer.Option("--client-id")] = None,
    ticket_id: Annotated[int | None, typer.Option("--ticket-id")] = None,
    tag: Annotated[str | None, typer.Option("--tag")] = None,
    search: Annotated[
        str | None, typer.Option("--search", "-q", help="Substring match on title/description.")
    ] = None,
    max_records: Annotated[int, typer.Option("--max-records")] = 200,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    if status not in {"open", "done", "all"}:
        raise typer.BadParameter("--status must be 'open', 'done' or 'all'.")
    _run(
        _todo_list(
            status=status,
            mine=mine,
            client_id=client_id,
            ticket_id=ticket_id,
            tag=tag,
            search=search,
            max_records=max_records,
            profile=profile,
            output=output,
        )
    )


@todo_app.command("get")
def todo_get(
    item_id: str,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    _run(_todo_get(item_id=item_id, profile=profile, output=output))


@todo_app.command("complete")
def todo_complete(
    item_id: str,
    apply: Annotated[
        bool, typer.Option("--apply", help="Execute the completion (requires --yes).")
    ] = False,  # noqa: A002
    yes: Annotated[
        bool, typer.Option("--yes", help="Confirm the completion (requires --apply).")
    ] = False,
    profile: Annotated[str, typer.Option("--profile")] = "default",
    output: Annotated[str, typer.Option("--output", "-o")] = "json",
) -> None:
    execute = _resolve_apply(apply, yes)
    _run(_todo_complete(item_id=item_id, profile=profile, output=output, execute=execute))


@todo_app.command("web")
def todo_web(
    profile: Annotated[str, typer.Option("--profile")] = "default",
    host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port")] = 8766,
    reload: Annotated[bool, typer.Option("--reload")] = False,
) -> None:
    try:
        import uvicorn
    except ModuleNotFoundError as exc:
        raise typer.BadParameter(
            "Install halocli with the web extra: pip install 'halocli[web]'."
        ) from exc

    from halocli.todo_web import create_halo_todo_api

    typer.echo(
        f"Starting Halo Todo API at http://{host}:{port} (docs at http://{host}:{port}/docs)"
    )
    uvicorn.run(create_halo_todo_api(profile=profile), host=host, port=port, reload=reload)


async def _auth_test(*, profile: str, output: str) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        result = await client.test_auth()
    render({"ok": True, "profile": profile, "result": normalize_halo_result(result)}, output=output)


def _granted_scope(profile: str) -> dict[str, Any]:
    """Read the scope Halo actually granted, from whichever cache holds the token.

    Scope is fixed at token issuance (a refresh grant never widens it), so this
    is the authoritative answer for the token in use -- not the profile's
    requested scope.
    """
    payload: dict[str, Any] | None = None
    source = "keyring"
    try:
        payload = KeyringTokenCache().load(profile)
    except Exception:  # noqa: BLE001 - store unavailable: fall through to file cache
        payload = None
    if not payload:
        source = "file"
        try:
            payload = TokenCache(allow_file_cache=True).load(profile)
        except Exception:  # noqa: BLE001
            payload = None
    if not payload:
        return {"present": False, "source": None, "scope": [], "scope_text": None}
    raw = payload.get("scope")
    if isinstance(raw, str):
        scopes = sorted(set(raw.split()))
    elif isinstance(raw, list):
        scopes = sorted({str(item) for item in raw})
    else:
        scopes = []
    return {
        "present": True,
        "source": source,
        "scope": scopes,
        "scope_text": " ".join(scopes) or None,
        "expires_at": payload.get("expires_at"),
        "token_type": payload.get("token_type"),
    }


async def _auth_whoami(*, profile: str, output: str, check: list[str]) -> None:
    halo_profile = load_profile(profile)
    scope_info = _granted_scope(profile)

    identity: dict[str, Any] | None = None
    probes: list[dict[str, Any]] = []
    async with HaloClient(halo_profile, profile_name=profile) as client:
        try:
            me = normalize_halo_result(await client.test_auth())
            if isinstance(me, dict):
                identity = {
                    "id": me.get("id"),
                    "name": me.get("name"),
                    "email": me.get("email"),
                    "team": me.get("team"),
                    "jobtitle": me.get("jobtitle"),
                    "is_agent": me.get("is_agent"),
                }
        except Exception as exc:  # noqa: BLE001 - identity is best-effort below
            identity = {"error": str(exc)}

        for path in check:
            clean = path.strip()
            if not clean.startswith("/"):
                clean = f"/{clean}"
            entry: dict[str, Any] = {"endpoint": clean, "method": "GET"}
            try:
                # Read-only probe with a one-record page; never a write.
                result = await client.raw("GET", clean, params={"take": 1})
                entry["reachable"] = True
                entry["sample"] = normalize_halo_result(result)
            except HaloCLIError as exc:
                entry["reachable"] = False
                entry["category"] = exc.category
                entry["status_code"] = exc.status_code
                entry["error"] = str(exc)
                if exc.category == "permission":
                    entry["diagnostic"] = diagnose_permission_failure(exc)
            except Exception as exc:  # noqa: BLE001
                entry["reachable"] = False
                entry["category"] = classify_error(exc).category
                entry["error"] = str(exc)
            probes.append(entry)

    requested = halo_profile.scope
    payload: dict[str, Any] = {
        "ok": True,
        "profile": profile,
        "tenant_url": halo_profile.tenant_url,
        "auth_mode": halo_profile.auth_mode,
        "client_id": halo_profile.client_id,
        "requested_scope": requested,
        "granted_scope": scope_info,
        "identity": identity,
    }
    if scope_info.get("present") and requested and scope_info.get("scope_text") != requested:
        payload["scope_note"] = (
            "Granted scope differs from the profile's requested scope. Halo narrows "
            "the grant to what the API application's Permissions tab allows; a 403 "
            "means an endpoint needs a scope that was not granted. Probe one with "
            "`halocli auth whoami --check /Invoice` (substitute the endpoint you "
            "called)."
        )
    if probes:
        payload["checks"] = probes
        payload["checks_all_reachable"] = all(entry.get("reachable") for entry in probes)
    render(payload, output=output)


async def _auth_discover(*, tenant_url: str, profile: str | None, save: bool, output: str) -> None:
    result = await discover_auth(tenant_url)
    saved = False
    if save:
        if not profile:
            raise typer.BadParameter("--save requires --profile.")
        if result.status != DiscoveryStatus.INTERACTIVE_SUPPORTED:
            raise typer.BadParameter(
                "Discovery did not confirm interactive support; profile was not updated."
            )
        update_profile(
            profile,
            {
                "tenant_url": result.tenant_url,
                "auth_mode": "halo_interactive",
                "interactive_discovered": True,
                "authorization_endpoint": result.authorization_endpoint,
                "token_endpoint": result.token_endpoint,
            },
        )
        saved = True
    payload = result.model_dump(mode="json")
    payload["saved_profile"] = profile if saved else None
    render(payload, output=output)


async def _auth_login_exchange(
    *,
    profile: str,
    halo_profile: HaloProfile,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    allow_file_token_cache: bool,
) -> None:
    data = {
        "grant_type": "authorization_code",
        "client_id": halo_profile.client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    if halo_profile.client_secret:
        data["client_secret"] = halo_profile.client_secret
    async with httpx.AsyncClient(timeout=halo_profile.timeout) as http:
        response = await http.post(
            halo_profile.token_endpoint or halo_profile.auth_token_url, data=data
        )
    if response.status_code >= 300:
        err = RuntimeError(f"HTTP {response.status_code}: {response.text[:500]}")
        err.response = response  # type: ignore[attr-defined]
        raise classify_error(err, endpoint="/auth/token")
    token = TokenPayload.model_validate(response.json())
    token_data = token.model_dump(exclude_none=True)
    token_data["expires_at"] = time.time() + token.expires_in
    if allow_file_token_cache:
        TokenCache(halo_profile, allow_file_cache=True).save(profile, token_data)
        store = "file"
    else:
        secure_cache = KeyringTokenCache()
        secure_cache.save(profile, token_data)
        store = secure_cache.store_label()
    render(
        {
            "ok": True,
            "profile": profile,
            "token_store": store,
            "expires_in": token.expires_in,
            "has_refresh_token": bool(token.refresh_token),
        },
        output="json",
    )


def _warn_unknown_list_params(resource: HaloResource, params: dict[str, str]) -> None:
    """Halo silently IGNORES undocumented query params - warn instead of lying.

    /Tickets alone documents 194 params; a typo like `assigned_to` returns
    the entire tenant as if the filter worked. Close matches come from the
    spec (e.g. assigned_to -> agent_id). Warnings never fail the command:
    undocumented-but-working params exist.
    """
    if not params:
        return
    spec = load_spec()
    if not spec:
        return
    op = spec.get("paths", {}).get(resource.endpoint, {}).get("get") or {}
    documented = {p.get("name") for p in op.get("parameters", []) if p.get("name")}
    for key in params:
        if key in documented:
            continue
        # High cutoff: a misleading guess is worse than none (semantic gaps
        # like assigned_to vs agent_id don't survive it; clinet_id does).
        match = difflib.get_close_matches(key, sorted(documented), n=1, cutoff=0.72)
        hint = f" - did you mean '{match[0]}'?" if match else ""
        warn(
            f"--param {key} is not documented for GET {resource.endpoint}; "
            f"Halo will most likely ignore it.{hint}"
        )


async def _list_resource(
    *,
    resource: HaloResource,
    profile: str,
    output: str,
    open_only: bool,
    page_size: int,
    max_pages: int | None,
    max_records: int | None,
    fetch_all: bool,
    params: dict[str, str],
    no_labels: bool = False,
) -> None:
    if resource.name == "tickets" and open_only:
        params["open_only"] = "true"
    _warn_unknown_list_params(resource, params)
    # --all opts out of the default record ceiling; explicit --max-* always wins.
    effective_max_records = max_records
    if not fetch_all and effective_max_records is None and max_pages is None:
        effective_max_records = DEFAULT_LIST_LIMIT
    halo_profile = load_profile(profile)
    stats: dict[str, Any] = {}
    async with HaloClient(halo_profile, profile_name=profile) as client:
        rows = await list_all(
            lambda **kwargs: client.list_resource(resource.name, **kwargs),
            page_size=page_size,
            max_pages=max_pages,
            max_records=effective_max_records,
            list_key=resource.list_key,
            stats=stats,
            cursor_paging=resource.cursor_paging,
            **params,
        )
        # Hydrate tenant labels for bare foreign keys (status_id ->
        # status_name) so operators never need a mapping table. Opt out with
        # --no-labels; skipped entirely when there is nothing to resolve.
        labels_added = await hydrate_items(client, rows, enabled=not no_labels)
    payload: dict[str, Any] = {"resource": resource.name, "count": len(rows), "items": rows}
    if labels_added:
        payload["labels_added"] = labels_added
    if stats.get("paging_ignored"):
        # Halo answered page 2 with page 1 verbatim (issue #24): the endpoint
        # ignores paging. The duplicate was never appended, and one
        # single-page recovery bounded by the caller's limits was attempted.
        payload["paging_ignored"] = True
    if stats.get("truncated"):
        # Say so plainly: a truncated payload must never read as a complete one.
        payload["truncated"] = True
        payload["total_available"] = stats.get("record_count")
        if stats.get("paging_ignored"):
            payload["hint"] = (
                f"Halo ignores paging on this endpoint (page 2 repeats page 1) "
                f"and returned {len(rows)} of {stats.get('record_count') or 'unknown'} "
                "records in a single page."
            )
        else:
            payload["hint"] = (
                f"Stopped at {len(rows)} of "
                f"{stats.get('record_count') or 'unknown'} records. "
                "Pass --all to fetch every record."
            )
    render(payload, output=output, table_fields=resource.table_fields)


async def _get_resource(
    *,
    resource: HaloResource,
    item_id: str,
    profile: str,
    output: str,
    no_labels: bool = False,
) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        item = await client.get_resource(resource.name, item_id)
        labels_added = await hydrate_items(
            client, [item] if isinstance(item, dict) else [], enabled=not no_labels
        )
    payload: dict[str, Any] = {
        "resource": resource.name,
        "id": item_id,
        "item": normalize_halo_result(item),
    }
    if labels_added:
        payload["labels_added"] = labels_added
    render(payload, output=output, table_fields=resource.table_fields)


def _resolve_apply(apply: bool, yes: bool) -> bool:
    """Normalize the `--apply --yes` pair into a single execute decision.

    Both flags are required to write (matching `halocli raw`); preview is the default
    when neither is given. Passing exactly one is a usage error, not a silent preview —
    a half-confirmed write flag deserves a loud refusal.
    """
    if apply and yes:
        return True
    if apply or yes:
        raise typer.BadParameter(
            "Writes require both --apply and --yes (preview is the default; "
            "pass --apply --yes to execute)."
        )
    return False


def _require_payload(body: object) -> dict:
    if not isinstance(body, dict):
        raise typer.BadParameter("--data must decode to a JSON object.")
    return body


async def _write_resource(
    *,
    resource: HaloResource,
    payload: dict,
    update: bool,
    profile: str,
    apply: bool,
) -> dict:
    if not apply:
        # Preview: zero network calls, so no profile/client is needed.
        return await execute_write(None, resource, payload, update=update, apply=False)
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        result = await execute_write(client, resource, payload, update=update, apply=True)
        # Post-apply results echo Halo's row (often bare ids): hydrate labels
        # where a live client exists. Previews stay untouched (zero-network).
        inner = result.get("result")
        if isinstance(inner, dict):
            await hydrate_items(client, [inner])
        return result


async def _delete_command(
    *,
    resource: HaloResource,
    item_id: str,
    params: dict[str, str],
    profile: str,
    apply: bool,
) -> dict:
    # Validate before loading a profile: a refused delete must not reach the client.
    preview = await delete_resource(None, resource, item_id, params=params, apply=False)
    if not apply or not preview["ok"]:
        return preview
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        return await delete_resource(client, resource, item_id, params=params, apply=True)


def _mask_sensitive(value: Any) -> Any:
    """Deep-copy ``value`` with credential-shaped fields masked for display.

    Rendered write payloads are echoed to stdout (preview and post-apply), and
    `users update --data '{"new_password": ...}'` would print the submitted
    credential into terminals and CI logs (CodeRabbit Medium, PR #29). Only
    the display copy is masked - the wire payload is untouched. Keys are
    masked when they look credential-shaped (password/secret/verifier/token);
    values keep their JSON type so the preview shape stays readable.
    """
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for key, item in value.items():
            if re.search(r"password|secret|code_verifier|_token$|^token$", str(key), re.I):
                masked[key] = "***"
            else:
                masked[key] = _mask_sensitive(item)
        return masked
    if isinstance(value, list):
        return [_mask_sensitive(item) for item in value]
    return value


def _finish_write(result: dict, *, output: str) -> None:
    """Render a resource write result (preview or apply) and exit 1 on failure.

    Credentials in the echoed payload are masked on the way to stdout
    (_mask_sensitive); nothing about the request actually sent changes.
    """
    render(_mask_sensitive(result), output=output)
    if not result.get("ok"):
        raise typer.Exit(1)


def _build_operation_path(op: ResourceOperation, values: list[str]) -> str:
    """Fill the operation's `{name}` placeholders with `values`, in template order.

    Each value is percent-encoded with an empty safe set so a path argument can
    never inject `/`, `?` or `#` into the request path. The leftover-placeholder
    check is defensive: a template that still contains braces means arity and
    template drifted apart, which must be a usage error, not a broken request.
    """
    path = op.path
    for name, value in zip(op.args, values):
        path = path.replace("{" + name + "}", quote(value, safe=""))
    if "{" in path or "}" in path:
        raise typer.BadParameter(
            f"Could not substitute every path placeholder in {op.path!r} "
            f"from {len(values)} path argument(s)."
        )
    return path


def _file_preview(file: Path | None) -> dict[str, Any] | None:
    """Preview metadata for `--file`: name and size, without loading the bytes."""
    if file is None:
        return None
    return {"name": file.name, "size": file.stat().st_size}


def _multipart_files(file: Path) -> dict[str, Any]:
    """Read `file` once and shape it as Halo's `file` multipart form field."""
    content = file.read_bytes()
    content_type = mimetypes.guess_type(file.name)[0]
    if content_type:
        return {"file": (file.name, content, content_type)}
    return {"file": (file.name, content)}


def _load_data_argument(data: str | None) -> object:
    """Parse `--data` for a command (dict, list, or any other JSON value).

    A file path is read as-is; anything else must decode as JSON. A body that
    fails to decode is a pre-network validation failure: it renders through
    `render_error` like `raw`'s spec-validation refusals and exits 1 instead
    of raising a raw JSONDecodeError traceback (which is what the resource
    create/update paths did before this was unified).
    """
    if data is None:
        return None
    try:
        return _load_body(data)
    except (ValueError, OSError) as exc:
        render_error(
            {
                "ok": False,
                "category": "validation",
                "status_code": None,
                "error": f"Invalid --data: {exc}",
            }
        )
        raise typer.Exit(1) from exc


async def _run_operation(
    *,
    resource: HaloResource,
    op: ResourceOperation,
    path: str,
    params: dict[str, str],
    body: object | None,
    file: Path | None,
    save: Path | None,
    profile: str,
    output: str,
) -> None:
    """Execute one nested operation for real and render its result.

    Previews never reach here (they render from the command itself with zero
    network calls), so this helper always loads a profile and performs a request.
    Halo/transport failures surface as `HaloCLIError` and are rendered by `_run`,
    which exits 1. A `bytes` response is either written to `--save` or reported by
    length — raw bytes are never dumped into the JSON output.
    """
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        kwargs: dict[str, Any] = {"params": params}
        if body is not None:
            kwargs["json_body"] = body
        if op.multipart:
            assert file is not None  # guarded in _operation_command before this call
            kwargs["files"] = _multipart_files(file)
        result = await client.request(op.method, path, **kwargs)
    payload: dict[str, Any] = {
        "ok": True,
        "resource": resource.name,
        "operation": op.name,
        "method": op.method,
        "endpoint": path,
    }
    if isinstance(result, bytes):
        if save is not None:
            save.parent.mkdir(parents=True, exist_ok=True)
            save.write_bytes(result)
            payload["saved"] = str(save)
            payload["bytes"] = len(result)
        else:
            payload["binary"] = True
            payload["bytes"] = len(result)
            payload["hint"] = "pass --save PATH to write the bytes to a file"
    else:
        if op.write:
            payload["apply"] = True
        payload["result"] = normalize_halo_result(result)
    render(payload, output=output)


async def _raw(
    *,
    profile: str,
    output: str,
    method: str,
    path: str,
    params: dict[str, str],
    body: object,
    spec_warnings: list[str] | None = None,
) -> dict:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        result = await client.raw(method, path, params=params, body=body)
    payload = {"ok": True, "body": normalize_halo_result(result)}
    if spec_warnings:
        payload["spec_warnings"] = spec_warnings
    render(payload, output=output)
    return payload


async def _todo_add(
    *,
    title: str,
    profile: str,
    output: str,
    description: str,
    owner: int | None,
    due: date | None,
    tags: list[str],
    execute: bool,
) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        repository = HaloTodoRepository(client)
        if not execute:
            # Preview shows the EXACT wire payload; resolving the default owner
            # is a read (network), never a write - the POST stays gated.
            resolved_owner = owner if owner is not None else await repository._current_agent_id()
            preview = appointment_payload(
                title=title,
                description=description,
                owner=resolved_owner,
                due=due,
                priority="normal",
                client_id=None,
                site_id=None,
                ticket_id=None,
                tags=tags,
                source_metadata={"source": "halocli"},
            )
            render(
                {
                    "ok": True,
                    "apply": False,
                    "resource": "todos",
                    "payload": normalize_halo_result(preview),
                    "hint": "Pass --apply --yes to create this todo.",
                },
                output=output,
            )
            return
        todo = await repository.create(
            title=title,
            description=description,
            owner=owner,
            due=due,
            tags=tags,
        )
    render(
        {"ok": True, "apply": True, "resource": "todos", "todo": normalize_halo_result(todo)},
        output=output,
    )


async def _todo_list(
    *,
    status: str,
    mine: bool,
    client_id: int | None,
    ticket_id: int | None,
    tag: str | None,
    search: str | None,
    max_records: int,
    profile: str,
    output: str,
) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        todos = await HaloTodoRepository(client).list(
            status=None if status == "all" else status,
            mine=mine,
            client_id=client_id,
            ticket_id=ticket_id,
            tag=tag,
            q=search,
            max_records=max_records,
        )
    render(
        {"resource": "todos", "count": len(todos), "items": normalize_halo_result(todos)},
        output=output,
        table_fields=("id", "title", "status", "due_date", "priority", "owner"),
    )


async def _todo_get(*, item_id: str, profile: str, output: str) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        item = await HaloTodoRepository(client).get(item_id)
    render(
        {"resource": "todos", "id": item_id, "item": normalize_halo_result(item)},
        output=output,
        table_fields=("id", "title", "status", "due_date", "priority", "owner"),
    )


async def _todo_complete(*, item_id: str, profile: str, output: str, execute: bool) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        repository = HaloTodoRepository(client)
        # Read first: previews stay useful (title shown) and a missing id
        # fails loudly BEFORE any write attempt.
        existing = await repository.get(item_id)
        if not execute:
            render(
                {
                    "ok": True,
                    "apply": False,
                    "resource": "todos",
                    "todo": normalize_halo_result(existing),
                    "payload": {
                        "id": existing.get("id"),
                        "is_task": True,
                        "complete_status": 0,  # Halo convention: 0 = done, -1 = open
                        "complete_date": "<set at apply time>",
                    },
                    "hint": "Pass --apply --yes to complete this todo.",
                },
                output=output,
            )
            return
        completed = await repository.complete(item_id)
    render(
        {"ok": True, "apply": True, "resource": "todos", "todo": normalize_halo_result(completed)},
        output=output,
    )


async def _todo_import_ms_apply(
    *,
    repository,
    profile: str,
    list_name: str | None,
    include_completed: bool,
    max_records: int | None,
    complete_source: bool,
    output: str,
) -> None:
    halo_profile = load_profile(profile)
    async with HaloClient(halo_profile, profile_name=profile) as client:
        results = await import_tasks(
            repository,
            HaloTodoRepository(client),
            list_name=list_name,
            include_completed=include_completed,
            max_records=max_records,
            complete_source=complete_source,
        )
    imported = [item for item in results if item.get("imported")]
    failed = [item for item in results if item.get("error")]
    completed = [item for item in results if item.get("source_completed")]
    render(
        {
            "source": "microsoft.todo",
            "apply": True,
            "complete_source": complete_source,
            "count": len(results),
            "imported_count": len(imported),
            "source_completed_count": len(completed),
            "failed_count": len(failed),
            "items": normalize_halo_result(results),
        },
        output=output,
    )


def _parse_params(values: list[str]) -> dict[str, str]:
    params: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise typer.BadParameter(f"Invalid --param {value!r}; expected key=value.")
        key, item = value.split("=", 1)
        params[key] = item
    return params


def _normalize_auth_mode(value: str) -> AuthMode:
    normalized = value.strip().lower().replace("-", "_")
    allowed = {"client_credentials", "halo_interactive", "entra_broker"}
    if normalized not in allowed:
        raise typer.BadParameter(
            "Invalid auth mode. Expected client-credentials, halo-interactive, or entra-broker."
        )
    # Narrowed: membership in `allowed` proves the Literal above.
    return cast(AuthMode, normalized)


def _refuse_unconfirmed_login(profile: str) -> None:
    raise typer.BadParameter(
        f"Interactive Halo auth is not confirmed for profile '{profile}'. "
        "Run 'halocli auth discover --tenant-url ...' first and keep using "
        "client-credentials until discovery reports interactive support."
    )


def _delete_token(profile: str) -> bool:
    deleted = False
    try:
        deleted = KeyringTokenCache().delete(profile) or deleted
    except Exception:
        pass
    return TokenCache(allow_file_cache=True).delete(profile) or deleted


def _load_body(value: str | None) -> object:
    if value is None:
        return None
    path = Path(value)
    if path.exists():
        value = path.read_text(encoding="utf-8")
    return json.loads(value)


def _run(coro):
    try:
        return asyncio.run(coro)
    except HaloCLIError as exc:
        render_error(
            {
                "ok": False,
                "category": exc.category,
                "status_code": exc.status_code,
                "error": str(exc),
                "diagnostic": diagnose_permission_failure(exc),
            }
        )
        raise typer.Exit(1) from exc
    except Exception as exc:
        err = classify_error(exc)
        render_error(
            {
                "ok": False,
                "category": err.category,
                "status_code": err.status_code,
                # A message-less exception (httpx.ReadTimeout()) must not render
                # as an empty string: fall back to the classified message.
                "error": str(exc) or str(err),
                "diagnostic": diagnose_permission_failure(err),
            }
        )
        raise typer.Exit(1) from exc
