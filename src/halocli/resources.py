from __future__ import annotations

from dataclasses import dataclass, field


_EP_Actions = "/Actions"
_EP_Address = "/Address"
_EP_Agent = "/Agent"
_EP_AgentCheckIn = "/AgentCheckIn"
_EP_Appointment = "/Appointment"
_EP_Asset = "/Asset"
_EP_AssetGroup = "/AssetGroup"
_EP_AssetType = "/AssetType"
_EP_BudgetType = "/BudgetType"
_EP_CRMNote = "/CRMNote"
_EP_CRMNoteReply = "/CRMNoteReply"
_EP_CallLog = "/CallLog"
_EP_CallScript = "/CallScript"
_EP_CannedText = "/CannedText"
_EP_Category = "/Category"
_EP_Certificate = "/Certificate"
_EP_Client = "/Client"
_EP_Contactgroup = "/Contactgroup"
_EP_Contactgroupcontact = "/Contactgroupcontact"
_EP_ContractSchedulePlan = "/ContractSchedulePlan"
_EP_CostCentres = "/CostCentres"
_EP_CustomIntegration = "/CustomIntegration"
_EP_CustomIntegrationMethod = "/CustomIntegrationMethod"
_EP_CustomTable = "/CustomTable"
_EP_EmailTemplate = "/EmailTemplate"
_EP_EmailTemplateVariable = "/EmailTemplateVariable"
_EP_FAQLists = "/FAQLists"
_EP_Field = "/Field"
_EP_FieldGroup = "/FieldGroup"
_EP_FieldInfo = "/FieldInfo"
_EP_Holiday = "/Holiday"
_EP_ItemGroup = "/ItemGroup"
_EP_ItemStock = "/ItemStock"
_EP_KBArticle = "/KBArticle"
_EP_Lookup = "/Lookup"
_EP_Organisation = "/Organisation"
_EP_Outcome = "/Outcome"
_EP_PdfTemplate = "/PdfTemplate"
_EP_Priority = "/Priority"
_EP_Product = "/Product"
_EP_ProductComponent = "/ProductComponent"
_EP_Qualification = "/Qualification"
_EP_Release = "/Release"
_EP_ReleaseNoteGroup = "/ReleaseNoteGroup"
_EP_ReleasePipeline = "/ReleasePipeline"
_EP_ReleaseType = "/ReleaseType"
_EP_Service = "/Service"
_EP_ServiceCategory = "/ServiceCategory"
_EP_Site = "/Site"
_EP_Status = "/Status"
_EP_StockBin = "/StockBin"
_EP_Supplier = "/Supplier"
_EP_Tags = "/Tags"
_EP_Team = "/Team"
_EP_TicketArea = "/TicketArea"
_EP_TicketType = "/TicketType"
_EP_TicketTypeGroup = "/TicketTypeGroup"
_EP_Tickets = "/Tickets"
_EP_TimesheetEvent = "/TimesheetEvent"
_EP_ToDo = "/ToDo"
_EP_ToDoGroup = "/ToDoGroup"
_EP_Users = "/Users"
_EP_Webhook = "/Webhook"
_EP_Workday = "/Workday"
_EP_Workflow = "/Workflow"
_EP_itemsupplier = "/itemsupplier"


@dataclass(frozen=True)
class ResourceOperation:
    """A first-class command for one nested endpoint under a resource.

    Example: ``halo invoices pdf 42`` → ``POST /Invoice/PDF/{id}``.

    ``path`` must be the *exact* spec path template (including ``{id}`` placeholders)
    so the coverage oracle can verify it against the vendored OpenAPI document.
    ``args`` lists the path parameters in template order; the CLI validates arity
    and substitutes them positionally.

    ``verification`` records how much we actually know, honestly:

    * ``live``             — probed against the real tenant, works
    * ``live:403`` / ``live:500`` / ``live:404`` — probed; tenant answered that status
    * ``route-verified``   — route existence proven (400 on a malformed id vs the
                             known-missing control), but no live data to fetch
    * ``spec``             — documented in the vendored spec, not probed (writes
                             are never fired at a real tenant without an operator)
    """

    name: str
    method: str
    path: str
    args: tuple[str, ...] = ()
    body: bool = False
    multipart: bool = False
    summary: str = ""
    verification: str = "spec"
    # Name of a custom CLI implementation registered in cli.py. Empty means the
    # generic dispatcher (preview/apply, --data/--file/--save) is used. Set it
    # when an operation needs behaviour the generic path cannot express, e.g.
    # `reports run` (execute a report and shape its result set) or
    # `reports clone` (derive the body from another report). Kept on the
    # declaration, not in a cli.py lookup table, so renaming the operation
    # cannot silently fall back to the generic implementation.
    handler: str = ""

    # POST is not always a write: `reports sql` executes a SELECT-only
    # statement through POST /Report, and Halo's `_testonly` execution never
    # persists anything. Declaring it here keeps capability summaries and MCP
    # metadata from advertising an apply gate the command does not have.
    read_only: bool = False

    @property
    def write(self) -> bool:
        if self.read_only:
            return False
        return self.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}


@dataclass(frozen=True)
class HaloResource:
    name: str
    endpoint: str
    aliases: tuple[str, ...] = field(default_factory=tuple)
    table_fields: tuple[str, ...] = ("id", "name")
    list_key: str | None = None
    supports_get: bool = True
    # Write metadata. Halo convention: POST to the collection creates a record when no
    # `id` is supplied and updates the record when `id` is set; DELETE removes
    # `{collection}/{id}`. Resources without write metadata stay read-only.
    create_endpoint: str | None = None
    update_endpoint: str | None = None
    required_create_fields: tuple[str, ...] = ()
    required_update_fields: tuple[str, ...] = ()
    supports_delete: bool = False
    # Query parameters Halo demands on DELETE beyond the id in the path. The spec
    # does not document them, so each entry comes from live evidence.
    required_delete_params: tuple[str, ...] = ()
    # Fields shown in a dry-run preview; when empty, defaults to id + required fields.
    write_preview_fields: tuple[str, ...] = ()
    # First-class commands for nested endpoints (see ResourceOperation).
    operations: tuple[ResourceOperation, ...] = ()
    # Cursor-paged endpoints: no page numbers exist and the pageinate trio
    # is ignored. The spec documents count + newer_than_id/older_than_id,
    # and live probes proved them (mirror_evidence.json -> feed_cursor_proof:
    # count sets the window, older_than_id returns a strictly-older disjoint
    # window). list_all walks these via older_than_id instead of page_no.
    cursor_paging: bool = False

    @property
    def command_names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)

    @property
    def supports_create(self) -> bool:
        return self.create_endpoint is not None

    @property
    def supports_update(self) -> bool:
        return self.update_endpoint is not None

    @property
    def supports_write(self) -> bool:
        return self.supports_create or self.supports_update

    @property
    def effective_write_preview_fields(self) -> tuple[str, ...]:
        """Preview shape: the explicit override, else id plus the required fields."""
        if self.write_preview_fields:
            return self.write_preview_fields
        merged: list[str] = []
        for key in ("id", *self.required_create_fields, *self.required_update_fields):
            if key not in merged:
                merged.append(key)
        return tuple(merged)


RESOURCES: tuple[HaloResource, ...] = (
    HaloResource(
        "tickets",
        _EP_Tickets,
        aliases=("ticket",),
        table_fields=("id", "summary", "status_name", "client_name", "agent_name"),
        # POST /Tickets creates (no id) and updates (id set) — closing is an update that
        # sets status_id. Halo docs vary: some instances also require client_id and
        # tickettype_id on create, so only summary is enforced here. DELETE /Tickets/{id}.
        create_endpoint=_EP_Tickets,
        update_endpoint=_EP_Tickets,
        required_create_fields=("summary",),
        required_update_fields=("id",),
        supports_delete=True,
        # Declare the standard ticket write shape so a normal create or update
        # previews without "not part of the write shape" noise. Extras still
        # warn and are forwarded untouched.
        write_preview_fields=(
            "id",
            "summary",
            "details",
            "details_html",
            "client_id",
            "site_id",
            "user_id",
            "tickettype_id",
            "team_id",
            "team",
            "agent_id",
            "category_1",
            "categoryid_1",
            "category_2",
            "categoryid_2",
            "category_3",
            "categoryid_3",
            "category_4",
            "categoryid_4",
            "status_id",
            "priority_id",
            "source",
            "excludefromsla",
            "sla_id",
            "parent_id",
        ),
        operations=(
            ResourceOperation(
                "create-object",
                "POST",
                "/Tickets/Object",
                body=True,
                summary="Create a single ticket object (spec summary empty; POST-with-id updates)",
                verification="live-dev",
            ),
            ResourceOperation(
                "set-billable-project",
                "POST",
                "/Tickets/SetBillableProject",
                summary="Set a ticket's billable project (query params; no request body per spec)",
            ),
            ResourceOperation(
                "view",
                "POST",
                "/Tickets/View",
                body=True,
                summary="Run a saved ticket view (POST-as-read; still write-gated)",
                verification="live-dev",
            ),
            ResourceOperation(
                "process-children",
                "POST",
                "/Tickets/processchildren",
                body=True,
                summary="Process a ticket's child tickets",
            ),
            ResourceOperation(
                "salesmailbox",
                "GET",
                "/Tickets/salesmailbox",
                summary="Sales mailbox info; this tenant answers 500 (server error)",
                verification="live:500",
            ),
            ResourceOperation(
                "vote",
                "POST",
                "/Tickets/vote",
                body=True,
                summary="Cast a vote on a ticket",
                verification="live-dev",
            ),
            ResourceOperation(
                "zapier",
                "GET",
                "/Tickets/zapier",
                summary="Zapier integration config (live-verified against the tenant)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "client-cache",
        "/ClientCache",
        aliases=("clientcache",),
        # Promoted from junk ("vestigial-looking") on live+field evidence:
        # the dispatch portal's post-login bootstrap calls
        # GET /ClientCache?iscachebuild=true for ONE payload holding agent,
        # statuses, tickettypes, ticketareas, fieldinfos, agents, lookups,
        # fields, mailboxes and more (live probe2026-10-03 on the trial).
        # The response is a multi-array blob, not a row list: table output
        # shows the first array; use `halocli raw GET /ClientCache --param
        # iscachbuild=true` for the whole shape.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "clients",
        _EP_Client,
        aliases=("client",),
        table_fields=("id", "name", "accountmanager_name"),
        # POST /Client (Area) creates or updates by id; DELETE /Client/{id} exists.
        create_endpoint=_EP_Client,
        update_endpoint=_EP_Client,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "inactive"),
    ),
    HaloResource(
        "agents",
        _EP_Agent,
        aliases=("agent",),
        table_fields=("id", "name", "team", "use"),
        # POST /Agent (Uname) creates or updates by id; DELETE /Agent/{id} exists.
        # Assumption: name + email are required to create an agent (email is the login);
        # instances may differ.
        create_endpoint=_EP_Agent,
        update_endpoint=_EP_Agent,
        required_create_fields=("name", "email"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "email", "use", "team"),
        operations=(
            ResourceOperation(
                name="me",
                method="GET",
                path="/Agent/me",
                summary="The acting agent's identity claims (JWT claims envelope; 108 entries live)",
                verification="live",
            ),
            ResourceOperation(
                name="clear-cache",
                method="POST",
                path="/Agent/ClearCache",
                summary="Clear the agent's cached data (config action)",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "teams",
        _EP_Team,
        aliases=("team",),
        table_fields=("id", "name"),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Team,
        update_endpoint=_EP_Team,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "department_id", "inactive"),
        operations=(
            ResourceOperation(
                name="tree",
                method="GET",
                path="/Team/Tree",
                summary="Team tree with department nesting (bare array; 68 rows live)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "users",
        _EP_Users,
        aliases=("user",),
        # Live-verified 2026-10-01 (test user 4266, client 625, profile
        # thomas; full evidence trail in issue #28): creation succeeds with
        # firstname/surname/name/emailaddress/client_id/site_id - Halo
        # validates one error at a time ("Username must be entered" -> "A Site
        # must be selected"). `new_password` follows the tenant policy (>=16
        # chars, <=2 identical in a row, lower+upper+number+special) and sets
        # cleanly via update. Flagship use: POST with
        # {"id": N, "_revoke_authenticatorapp": true} resets end-user MFA - it
        # returns 200 even for unenrolled users (write-only flag, not echoed).
        # MFA state is NOT readable on this scope (authenticatorapp_configured
        # never returned, 0/9 users sampled) and there is no admin-side
        # enable: twofactor_enabled/authenticatorapp_configured are silently
        # ignored, and the portal is Entra SSO-fronted.
        table_fields=("id", "name", "client_name", "emailaddress"),
        create_endpoint=_EP_Users,
        update_endpoint=_EP_Users,
        # The spec declares ZERO required fields; this is the live-proven
        # create set. Halo's two hard errors named `name` and `site_id`
        # explicitly; firstname/surname/client_id/emailaddress were in the
        # payload that worked and stay required until a minimal create proves
        # otherwise.
        required_create_fields=(
            "firstname",
            "surname",
            "name",
            "emailaddress",
            "client_id",
            "site_id",
        ),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=(
            "id",
            "name",
            "firstname",
            "surname",
            "emailaddress",
            "client_id",
            "site_id",
        ),
        operations=(
            ResourceOperation(
                name="prefs",
                method="POST",
                path="/Users/prefs",
                body=True,
                summary="Save user preferences (lang, theme, userdetails; spec-verified)",
                verification="spec",
            ),
        ),
    ),
    HaloResource(
        "kb",
        _EP_KBArticle,
        aliases=("kb-articles", "kb-article"),
        # Live-verified 2026-09-30: list -> 200 with envelope
        # {"articles": [...], "record_count": N} and real pagination (298
        # distinct rows across pages); GET /KBArticle/391 -> 200; malformed id
        # -> 400 validation (route-verified). table_fields corrected: live rows
        # carry `name` but never `title`. POST is a spec-declared bare array
        # (returns 201); execute_write's json_body=[payload] matches it, so no
        # custom handler is needed. POST/DELETE are fired live on the dev trial 2026-10-03
        # (no write authorization) -> writes stay verification: spec.
        table_fields=("id", "name", "type", "inactive", "date_edited"),
        list_key="articles",
        create_endpoint=_EP_KBArticle,
        update_endpoint=_EP_KBArticle,
        # The spec declares NO required fields on POST /KBArticle (requestBody,
        # schema and items all omit "required"). Assumption, per the `agents`
        # precedent: name (title) + description (body) are the minimum for a
        # useful article; Halo may accept less.
        required_create_fields=("name", "description"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "description", "resolution", "type", "inactive"),
        operations=(
            ResourceOperation(
                name="view",
                method="POST",
                path="/KBArticle/View",
                body=True,
                summary="Render an article view (POST-as-read)",
                verification="live-dev",
            ),
            ResourceOperation(
                name="vote",
                method="POST",
                path="/KBArticle/vote",
                body=True,
                summary="Cast a vote on a knowledge article",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "sites",
        _EP_Site,
        aliases=("site",),
        table_fields=("id", "name", "client_name"),
        # POST /Site creates or updates by id; DELETE /Site/{id} exists.
        create_endpoint=_EP_Site,
        update_endpoint=_EP_Site,
        required_create_fields=("name", "client_id"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "client_id", "sla_id", "inactive"),
        operations=(
            ResourceOperation(
                name="stock-bins",
                method="GET",
                path="/Site/StockBins",
                summary="Stock bin rows across the tenant (bare array; 14 rows live)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "assets",
        _EP_Asset,
        aliases=("asset",),
        table_fields=("id", "inventory_number", "name", "client_name", "site_name"),
        # POST /Asset (Device) creates or updates by id; DELETE /Asset/{id} exists.
        # Assumption: the Device schema has no "name" field — assets are identified by
        # inventory_number (+ assettype_id); only client_id is enforced as required.
        create_endpoint=_EP_Asset,
        update_endpoint=_EP_Asset,
        required_create_fields=("client_id",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=(
            "id",
            "inventory_number",
            "assettype_id",
            "client_id",
            "site_id",
        ),
        operations=(
            ResourceOperation(
                name="all-software-versions",
                method="GET",
                path="/Asset/GetAllSoftwareVersions",
                summary="Every software version row (bare array; 18,261 rows live - bounded by --max-records)",
                verification="live",
            ),
            ResourceOperation(
                name="next-tag",
                method="GET",
                path="/Asset/NextTag",
                summary="Next asset tag value ({last_tag, next_tag} object; live)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "actions",
        _EP_Actions,
        aliases=("action",),
        table_fields=("id", "ticket_id", "who", "note"),
        # POST /Actions creates a ticket action/note (ticket_id set, no id) or updates
        # one (id set); DELETE /Actions/{id} exists. LIVE EVIDENCE 2026-10-03 on the
        # trial (scripts/issue73_probe.py): create REQUIRES outcome_id - a bare
        # ticket_id+note gets "An Outcome must be entered", and the outcome must be
        # AGENT-ACCESSIBLE (id11 "Re-Assign" -> "You do not have access to this
        # Action"; id21 "Escalate" -> ok). The documented new_* change fields mutate
        # the ticket (impact3->2, urgency3->1, priority4->2 verified; safety flags
        # sendemail=false/sendsms=false/dont_do_rules=true keep it contained).
        # DELETE requires a ticket_id QUERY param ("ticket_id must be included when
        # deleting an Action"), declared below as required_delete_params.
        create_endpoint=_EP_Actions,
        update_endpoint=_EP_Actions,
        required_create_fields=("ticket_id", "note", "outcome_id"),
        required_update_fields=("id",),
        supports_delete=True,
        required_delete_params=("ticket_id",),
        write_preview_fields=("id", "ticket_id", "note", "outcome_id", "outcome", "hiddenfromuser"),
    ),
    HaloResource(
        "statuses",
        _EP_Status,
        aliases=("status",),
        table_fields=("id", "name", "use"),
        # POST /Status (TStatus) creates or updates by id; DELETE /Status/{id} exists.
        create_endpoint=_EP_Status,
        update_endpoint=_EP_Status,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "type", "sequence"),
    ),
    HaloResource(
        "priorities",
        _EP_Priority,
        aliases=("priority",),
        table_fields=("id", "name", "sequence"),
        # POST /Priority (Policy) creates or updates by id; DELETE /Priority/{id} exists.
        create_endpoint=_EP_Priority,
        update_endpoint=_EP_Priority,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "colour", "slaid"),
    ),
    HaloResource(
        "categories",
        _EP_Category,
        aliases=("category",),
        table_fields=("id", "name", "value"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Category,
        update_endpoint=_EP_Category,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "ticket-types",
        _EP_TicketType,
        aliases=("ticket-type", "tickettypes"),
        table_fields=("id", "name", "guid"),
        # Writes: spec-verified POST + DELETE /{id}; never fired at the
        # tenant (verification: spec). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_TicketType,
        update_endpoint=_EP_TicketType,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "slas",
        "/SLA",
        aliases=("sla",),
        table_fields=("id", "name"),
        # Writes: spec-verified POST + DELETE /{id} (never fired at the
        # tenant - verification: spec). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint="/SLA",
        update_endpoint="/SLA",
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "responsereset", "workday_id"),
    ),
    HaloResource(
        "appointments",
        _EP_Appointment,
        aliases=("appointment",),
        table_fields=("id", "subject", "agent_id", "start_date", "end_date"),
        # POST /Appointment creates or updates by id; DELETE /Appointment/{id} exists.
        # Assumption: subject + start_date + end_date are required; agent_id defaults to
        # the authenticated agent when omitted.
        #
        # Completion workflow (recipe proven in the workspace's
        # shared/halopsa/tools/timeentry.py::complete_appointment and exercised
        # live 2026-10-01): upserting an EXISTING appointment with
        # complete_status="0", complete_date, complete_timetaken (hours),
        # complete_notehtml and complete_agent_id marks it done on dispatch AND
        # logs the actual time (which may differ from the scheduled window -
        # that is the intended use: "a 30-min meeting that ran 2 hours").
        # Echo fields must ride along: agents=[{id,name,use}], user_id/ticket_id
        # (-1 when absent), note_html (invite HTML), followup_* mirrors,
        # agent_status, chargerate ("0" = no charge), utcoffset (240 = US/Eastern
        # minutes), apfaultidremoved (true when ticket_id is None/-1).
        # write_preview_fields covers that whole recipe so the preview shows it
        # and no pass-through warnings fire for it.
        create_endpoint=_EP_Appointment,
        update_endpoint=_EP_Appointment,
        required_create_fields=("subject", "start_date", "end_date"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=(
            "id",
            "subject",
            "agent_id",
            "start_date",
            "end_date",
            "allday",
            "is_private",
            "agents",
            "user_id",
            "ticket_id",
            "reminderminutes",
            "agent_status",
            "note_html",
            "is_task",
            "appointment_type_id",
            "shift_type_id",
            "followup_start_date",
            "followup_end_date",
            "followup_allday",
            "followup_is_private",
            "followup_user_id",
            "followup_reminderminutes",
            "followup_agent_status",
            "followup_note_html",
            "followup_agent_id",
            "complete_status",
            "chargerate",
            "complete_date",
            "complete_timetaken",
            "complete_notehtml",
            "complete_agent_id",
            "utcoffset",
            "apfaultidremoved",
        ),
    ),
    HaloResource(
        "contracts",
        # Verified against the live tenant (2026-09-28): GET /Contract is 404 —
        # the spec has no /Contract path at all. GET /ClientContract returns 200
        # (list verified; Halo's own array key is "contracts"), so reads point
        # there (client contracts; supplier contracts live at /SupplierContract,
        # which this tenant's agents get 403 on). Note: GET /ClientContract/{id}
        # returns 401 for a team-leader agent while list succeeds — Halo uses 401
        # for module-permission denial on detail endpoints, so `contracts get`
        # needs contract-module view rights that `contracts list` does not.
        "/ClientContract",
        aliases=("contract",),
        table_fields=("id", "client_name", "contracttype_name", "end_date"),
        # Read-only: POST exists on /ClientContract, but enabling it would silently
        # narrow "contracts" writes to client contracts only — a semantic decision,
        # not a mechanical one. DELETE /ClientContract/{id} exists in the spec but
        # stays disabled until that decision is made deliberately.
        supports_delete=False,
        operations=(
            ResourceOperation(
                name="next-ref",
                method="POST",
                path="/ClientContract/NextRef",
                body=True,
                summary="Compute the next contract reference from a contract-shaped body (returns the next ref; spec-verified, never fired)",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "invoices",
        "/Invoice",
        aliases=("invoice",),
        table_fields=("id", "invoice_number", "client_name", "total"),
        operations=(
            ResourceOperation(
                "pdf",
                "POST",
                "/Invoice/PDF/{id}",
                args=("id",),
                summary="Render an invoice PDF (binary response; use --save)",
                verification="live-dev",
            ),
            ResourceOperation(
                "view",
                "POST",
                "/Invoice/View",
                body=True,
                summary="Run a saved invoice view (POST-as-read; still write-gated)",
                verification="live-dev",
            ),
            ResourceOperation(
                "lines",
                "GET",
                "/Invoice/lines",
                summary="Invoice line items; 403 without billing permission",
                verification="live:403",
            ),
            ResourceOperation(
                "update-lines",
                "POST",
                "/Invoice/updatelines",
                body=True,
                summary="Update invoice line items from a JSON body",
            ),
            ResourceOperation(
                "void",
                "POST",
                "/Invoice/{id}/void",
                args=("id",),
                summary="Void an invoice (destructive; write-gated)",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "invoice-payments",
        "/InvoicePayment",
        aliases=("invoice-payment",),
        # Live-verified 2026-10-01: list -> 200, envelope
        # {"payments": [...], "record_count": N}; client_name/amount/date all
        # present on list rows. Read-only BY DESIGN (slice ④): recording a
        # payment is money-adjacent with no idempotency key in the schema, so
        # POST /InvoicePayment stays raw until a handler can pre-flight the
        # invoice and read the write back (recon risk rank: high).
        table_fields=("id", "invoice_id", "client_name", "amount", "date"),
        list_key="payments",
    ),
    HaloResource(
        "invoice-statuses",
        "/InvoiceStatus",
        aliases=("invoice-status",),
        # Live-verified 2026-10-01: list -> 200, envelope {"data": [...]}
        # (8 rows); the route takes no query parameters. GET prose (summary +
        # description) was missing upstream and is filled from
        # halo_overlay.json. Read-only for now: POST/DELETE are spec-
        # documented config writes, never fired (no write authorization) -
        # they can join the preview-first surface later without new risk
        # beyond status configuration.
        table_fields=("id", "status_name", "type"),
        list_key="data",
    ),
    HaloResource(
        "recurring-invoices",
        "/RecurringInvoice",
        aliases=("recurring-invoice",),
        # Live-verified 2026-10-01: list -> 200, envelope
        # {"invoices": [...], "page_size", "record_count"}; client_name,
        # total and nextcreationdate all present on list rows. Ids are
        # negative on this tenant (observed -240, -237). Read-only BY DESIGN
        # (slice ④): schedules mint real invoices, so POST
        # /RecurringInvoice/process (bulk-generates invoices from an id array)
        # and the upsert stay raw - the highest-stakes write in the recon
        # needs a preview that GETs each id and shows client/total/dates first.
        table_fields=("id", "client_name", "total", "nextcreationdate"),
        list_key="invoices",
    ),
    HaloResource(
        "opportunities",
        # Verified against the live tenant (2026-09-28): GET /Opportunity is 404;
        # the spec documents /Opportunities (GET/POST), which this agent gets 403
        # on — correct path, no Sales-module permission. Table fields unverified
        # for the same reason; missing columns drop out of table output harmlessly.
        "/Opportunities",
        aliases=("opportunity",),
        table_fields=("id", "summary", "client_name", "status_name"),
    ),
    HaloResource(
        "projects",
        # Verified against the live tenant (2026-09-28): GET /Project is 404;
        # GET /Projects returns 200 and is the only project read the v2 API
        # offers — the spec models it as fault-shaped ("List of Faults",
        # /Projects/{id} = "Get one Faults", /Projects/View = array[Faults]),
        # i.e. Halo exposes projects through the Faults schema rather than as
        # separate entities. Rows carry `summary`, not `name`/`status_name`.
        "/Projects",
        aliases=("project",),
        table_fields=("id", "summary", "client_name"),
    ),
    HaloResource(
        "suppliers",
        _EP_Supplier,
        aliases=("supplier",),
        table_fields=("id", "name"),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Supplier,
        update_endpoint=_EP_Supplier,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "email_address", "phone_number"),
    ),
    HaloResource(
        "items",
        "/Item",
        aliases=("item",),
        table_fields=("id", "name", "sku", "sales_price"),
    ),
    HaloResource(
        "quotations",
        "/Quotation",
        aliases=("quotation", "quotes", "quote"),
        # Live-verified 2026-09-30: list -> 200 (223 rows under "quotes");
        # GET /Quotation/79 -> 200 (total/lines present on the detail record
        # only). `quote_number` exists in neither the spec's QuotationHeader
        # nor this tenant, and `total` never appears on list rows - both
        # dropped from the table projection.
        table_fields=("id", "title", "client_name", "status", "date"),
        list_key="quotes",
        operations=(
            # All three are spec-documented bare-array POSTs with no path args
            # and no query params -> generic dispatcher (zero-network preview,
            # execution requires both --apply and --yes; --data passes through
            # verbatim, so supply the array). Never fired at the tenant (no
            # write authorization) -> verification: spec.
            ResourceOperation(
                name="lines",
                method="POST",
                path="/Quotation/Lines",
                body=True,
                summary="Add or replace quotation lines",
                verification="live-dev",
            ),
            ResourceOperation(
                name="approval",
                method="POST",
                path="/Quotation/Approval",
                body=True,
                summary="Record a quotation approval decision (id, result, token, signature)",
            ),
            ResourceOperation(
                name="view",
                method="POST",
                path="/Quotation/View",
                body=True,
                summary="Record a quotation view event (POST-as-read; still write-gated)",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "releases",
        _EP_Release,
        aliases=("release",),
        table_fields=("id", "name", "status_name"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Release,
        update_endpoint=_EP_Release,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "reports",
        "/Report",
        aliases=("report",),
        table_fields=("id", "name", "type"),
        operations=(
            # Both verified live against the tenant while building issue #15:
            # run executes via GET /Report/{id}?loadreport=true; clone POSTs an
            # array copy. See tests/test_reports_commands.py.
            #
            # `sql` re-homes ad-hoc SQL on POST /Report: `/CustomQuery` answers
            # 201 with a null-reference in run_result for every statement on
            # 2.250.77, so it is not a usable execution surface (its GET only
            # exposes id/top_max). Declared before `clone` so the ledger's
            # POST /Report mapping stays on the upsert command.
            ResourceOperation(
                name="sql",
                method="POST",
                path="/Report",
                summary=(
                    "Run one ad-hoc SELECT; rows under report.rows, both "
                    "_testonly and _loadreportonly required"
                ),
                verification="live",
                handler="report_sql",
                read_only=True,
            ),
            ResourceOperation(
                name="run",
                method="GET",
                path="/Report/{id}",
                args=("id",),
                summary="Execute the report; rows under report.rows (Halo caps at 50,000)",
                verification="live",
                handler="report_run",
            ),
            ResourceOperation(
                name="clone",
                method="POST",
                path="/Report",
                summary="Copy a report to a new id, stripping identity fields",
                verification="live",
                handler="report_clone",
            ),
            ResourceOperation(
                name="bookmark",
                method="POST",
                path="/Report/Bookmark",
                body=True,
                summary="Bookmark a report for the agent",
                verification="live-dev",
            ),
            ResourceOperation(
                name="create-pdf",
                method="POST",
                path="/Report/createpdf",
                body=True,
                summary="Generate a PDF rendering of a report (binary response)",
                verification="spec",
            ),
            ResourceOperation(
                name="print",
                method="POST",
                path="/Report/print",
                body=True,
                summary="Render a report for printing",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "timesheet-events",
        _EP_TimesheetEvent,
        aliases=("timesheet-event", "time-events"),
        # Live-verified 2026-10-01: response is a BARE array and count/page
        # params are IGNORED - each list call dumps everything (~1,567 rows,
        # ~1.1 MB; the paging machinery cannot bound it, issue #24), so pass
        # --param agent_id=N or ISO start_date/end_date to bound the fetch
        # (agent_id filter works; ISO datetime ranges work; date-only values
        # silently mis-filter).
        #
        # id semantics (all three write branches probed live, authorized):
        # - the API view exposes id=0 on EVERY row - the real TSEeventid is
        #   never surfaced, so get/update/delete cannot be driven from list
        #   output (route probes: malformed id -> 400, missing -> 404)
        # - create with no id -> 515 "Cannot insert NULL into TSEeventid";
        #   id=0 -> same 515; nonzero unknown id -> "Record not found"
        #   (POST-with-id is a strict update; the INSERT path never
        #   auto-assigns). Minimal creates are dead end-to-end.
        # - 1,557 of 1,567 rows carry action_number+ticket_id: ticket time is
        #   derived from POST /Actions, not created here.
        #
        # The WORKSPACE-PROVEN create recipe is QuickTime
        # (bifrost-workspace shared/halopsa/tools/timeentry.py::log_quicktime,
        # a production tool): {start_date, end_date, subject, note,
        # ticket_id: null, tickettype_id: null, lognewticket, client_id,
        # agent_id as STRING, agents: [{id, name}], event_type (0=work,
        # 1=break with break_type/break_note), charge_rate} - Halo then
        # auto-creates AND closes a lightweight ticket per entry (that is why
        # tickets titled "Quick Time - <agent> - <datetime>" exist). NOT fired
        # from halocli this session -> verification stays spec.
        # GET /TimesheetEvent/mine answers 403 for this agent (live:403).
        table_fields=("start_date", "end_date", "agent_id", "ticket_id", "timetaken", "subject"),
        create_endpoint=_EP_TimesheetEvent,
        update_endpoint=_EP_TimesheetEvent,
        # Spec declares NO required fields. Required = the QuickTime recipe's
        # always-present core: Halo derives duration from start/end (their
        # production payload sends no timetaken at all), so requiring
        # timetaken would block the proven workflow.
        required_create_fields=("subject", "start_date", "end_date"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=(
            "id",
            "subject",
            "start_date",
            "end_date",
            "timetaken",
            "note",
            "event_type",
            "break_type",
            "break_note",
            "lognewticket",
            "charge_rate",
            "agent_id",
            "agents",
            "ticket_id",
            "client_id",
        ),
        operations=(
            ResourceOperation(
                name="mine",
                method="GET",
                path="/TimesheetEvent/mine",
                summary="The signed-in agent's own timesheet events",
                verification="live:403",
            ),
            ResourceOperation(
                name="forecasting",
                method="GET",
                path="/Timesheet/forecasting",
                summary="Forecast rows for timesheet planning (bare array; 396 rows live)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "canned-text",
        _EP_CannedText,
        aliases=("canned-texts", "cannedtext", "canned"),
        # Live-verified 2026-10-01: GET /CannedText -> 200, BARE array (5 rows;
        # list_key therefore stays None - the default bare-array path handles
        # it); GET /CannedText/1 -> 200 (15 keys, _canupdate true, text/html
        # present). The spec's list response declares no content schema even
        # though the tenant returns JSON. POST/DELETE/favourite were never
        # fired (no write authorization) -> verification: spec.
        table_fields=("id", "name", "group_id", "restriction_type"),
        create_endpoint=_EP_CannedText,
        update_endpoint=_EP_CannedText,
        # The spec declares no required fields; name + text is the usable
        # minimum (live rows always carry both - a canned text without text
        # would be noise).
        required_create_fields=("name", "text"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "group_id", "text", "html"),
        operations=(
            ResourceOperation(
                name="favourite",
                method="POST",
                path="/CannedText/favourite",
                body=True,
                summary="Mark a canned text as favourite (body: id, ctid, unum)",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "searches",
        "/Search",
        # /Search/{id} does not exist in the spec (same class as expenses), so
        # supports_get stays False. The registry entry buys coverage and a
        # list command; the shaped UX is the top-level `halocli search <term>`
        # command - `searches list` sends GET /Search without a term and Halo
        # answers an empty array. Read-only: /Search is GET-only in the spec.
        supports_get=False,
        table_fields=("use", "id", "name", "summary", "client_name"),
    ),
    # --------------------------------------------------------------------------
    # Phase 2 batch 1 (2026-10-02): promoted from backlog with production GET
    # sweep evidence (sweep_results.json) - every table_field below was observed
    # on a live list row, list_key matches the observed envelope, and the
    # GET/{id} route answered validation-400 (route-verified, no record touched).
    # Reads-first: POST/DELETE stay backlog until a write batch promotes them.
    # --------------------------------------------------------------------------
    HaloResource(
        "outgoing",
        "/Outgoing",
        # Sweep 2026-10-02: envelope "outgoing", 702 rows, GET/{id} -> 400.
        table_fields=("id", "timestamp", "status", "type", "subject", "mailboxid"),
        list_key="outgoing",
    ),
    HaloResource(
        "outgoing-attempts",
        "/OutgoingAttempt",
        # Sweep 2026-10-02: envelope "attempts", 7,047 rows (delivery attempts
        # - mail-flow troubleshooting surface), GET/{id} -> 400.
        table_fields=("id", "attemptdate", "status", "errorsubcode"),
        list_key="attempts",
    ),
    HaloResource(
        "email-templates",
        _EP_EmailTemplate,
        # Sweep 2026-10-02: bare array, 94 rows, GET/{id} -> 400.
        table_fields=("id", "name", "description", "template_group", "sectionid"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_EmailTemplate,
        update_endpoint=_EP_EmailTemplate,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "description", "template_group"),
        operations=(
            ResourceOperation(
                name="preview",
                method="POST",
                path="/EmailTemplate/preview",
                body=True,
                summary="Render an email template preview without sending",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "tags",
        _EP_Tags,
        aliases=("tag",),
        # Sweep 2026-10-02: bare array, 103 rows, GET/{id} -> 400.
        table_fields=("id", "text", "type"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Tags,
        update_endpoint=_EP_Tags,
        required_create_fields=("text",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "text", "type"),
    ),
    HaloResource(
        "popup-notes",
        "/PopupNote",
        # Sweep 2026-10-02: bare array, 164 rows. No GET /PopupNote/{id} in
        # the spec at all -> supports_get False (searches/expenses class).
        supports_get=False,
        table_fields=("id", "client_id", "date_created", "read_status", "note"),
    ),
    HaloResource(
        "lookups",
        _EP_Lookup,
        # Sweep 2026-10-02: bare array, 1,122 rows, GET/{id} -> 400. The
        # value columns are instance-shaped (value4/value6 present live) -
        # columns kept exactly to what list rows returned.
        table_fields=("id", "lookupid", "name", "value4", "value5", "value6"),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - create+update fired live on the dev trial 2026-10-03; delete server-blocked; verification: live-dev-partial; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Lookup,
        update_endpoint=_EP_Lookup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "lookupid", "value4"),
        operations=(
            ResourceOperation(
                name="clear-cache",
                method="POST",
                path="/Lookup/ClearCache",
                summary="Clear lookup value caches",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "outcomes",
        _EP_Outcome,
        # Sweep 2026-10-02: bare array, 91 rows (TOutcome - ticket action
        # outcomes, 285p schema), GET/{id} -> 400.
        table_fields=("id", "buttonname", "colour", "chargerate", "actiongroup"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Outcome,
        update_endpoint=_EP_Outcome,
        required_create_fields=("buttonname",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "buttonname", "colour", "chargerate"),
    ),
    HaloResource(
        "call-log",
        _EP_CallLog,
        # Sweep 2026-10-02: envelope "calllog", rows present (thin tenant),
        # GET/{id} -> 400.
        table_fields=("id", "start_date", "callerid", "call_status", "client_name", "agent_id"),
        list_key="calllog",
        # Writes: spec-verified POST (POST-only: the spec offers no DELETE /{id}) - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_CallLog,
        update_endpoint=_EP_CallLog,
        required_create_fields=("summary",),
        required_update_fields=("id",),
        write_preview_fields=("id", "summary", "caller_primary_number", "client_id", "start_date"),
    ),
    HaloResource(
        "mailboxes",
        "/Mailbox",
        # Sweep 2026-10-02: bare array, 124p mailbox config rows, GET/{id} -> 400.
        table_fields=("id", "name", "display_address", "smtpaddress", "inbound_method", "enabled"),
    ),
    HaloResource(
        "charge-rates",
        "/ChargeRate",
        # Sweep 2026-10-02: bare array, 12 rows (billing charge-rate config),
        # GET/{id} -> 400. Read-only: billing config, writes stay backlog.
        table_fields=("id", "rate", "current_rate", "startdate", "area", "org"),
    ),
    # ------------------------------------------------------------------
    # Phase 2 batch 2 (2026-10-02): sweep-evidenced reads-first promotions.
    # Every table_field observed on a live row (sweep_results.json);
    # list_key matches the observed envelope; writes stay backlog.
    # ------------------------------------------------------------------
    HaloResource(
        "address",
        _EP_Address,
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "type", "date_active", "inactive", "line1", "line2"),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required fields are house choices
        # from the POST schema's own properties (spec declares required:
        # [] everywhere); tests bind them there. Promoted by the
        # tackle-the-25 decision pass (2026-10-02).
        create_endpoint=_EP_Address,
        update_endpoint=_EP_Address,
        required_create_fields=("site_id", "line1"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "site_id", "line1", "line2", "postcode", "type", "primary"),
    ),
    HaloResource(
        "agent-check-ins",
        _EP_AgentCheckIn,
        # Sweep 2026-10-02: envelope '<bare array>', 149 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "status", "timestamp", "agent_id"),
        # Writes: spec-verified POST (POST-only: the spec offers no DELETE /{id}) - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_AgentCheckIn,
        update_endpoint=_EP_AgentCheckIn,
        required_create_fields=("agent_id",),
        required_update_fields=("id",),
        write_preview_fields=("id", "agent_id", "status", "timestamp"),
    ),
    HaloResource(
        "approval-process",
        "/ApprovalProcess",
        # Sweep 2026-10-02: envelope '<bare array>', 5 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "guid", "hide_auto_approvals", "no_status_change"),
    ),
    HaloResource(
        "approval-process-rules",
        "/ApprovalProcessRule",
        # Sweep 2026-10-02: envelope '<bare array>', 3 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "type",
            "agent_name",
            "emailaddress",
            "accept_emailtemplate_id",
        ),
    ),
    HaloResource(
        "asset-groups",
        _EP_AssetGroup,
        # Sweep 2026-10-02: envelope '<bare array>', 13 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "autogroupnewquotelines",
            "connector",
            "default_quantity_decimal_places",
            "defaultsite",
        ),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_AssetGroup,
        update_endpoint=_EP_AssetGroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "asset-types",
        _EP_AssetType,
        # Sweep 2026-10-02: envelope '<bare array>', 34 rows, GET/{id} -> 400 (route-verified); name recovered via uncapped re-probe
        table_fields=("id", "name"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_AssetType,
        update_endpoint=_EP_AssetType,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "automations",
        "/Automation",
        # Sweep 2026-10-02: envelope 'automations', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "status",
            "date_processed",
            "executionStartTime",
            "last_attempt_date",
            "next_retry_date",
        ),
        list_key="automations",
    ),
    HaloResource(
        "billing-templates",
        "/BillingTemplate",
        # Sweep 2026-10-02: envelope '<bare array>', 4 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "active",
            "autotopupbyamount",
            "autotopupcostperhour",
            "autotopupthreshhold",
        ),
    ),
    HaloResource(
        "booking-types",
        "/BookingType",
        # Sweep 2026-10-02: envelope '<bare array>', 2 rows. No GET /BookingType/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=(
            "id",
            "name",
            "agentbooking_max_days_advance",
            "agentbooking_min_hours_advance",
            "appointment_type",
            "assettype_id",
        ),
    ),
    HaloResource(
        "budget-types",
        _EP_BudgetType,
        # Sweep 2026-10-02: envelope '<bare array>', 6 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "defaultrate"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_BudgetType,
        update_endpoint=_EP_BudgetType,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "defaultrate"),
    ),
    HaloResource(
        "cabs",
        "/CAB",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "all_must_approve",
            "approvals_needed",
            "guid",
            "rejection_threshold",
        ),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint="/CAB",
        update_endpoint="/CAB",
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "all_must_approve", "approvals_needed"),
    ),
    HaloResource(
        "call-scripts",
        _EP_CallScript,
        # Sweep 2026-10-02: envelope '<bare array>', 2 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "note", "category_1"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_CallScript,
        update_endpoint=_EP_CallScript,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "note", "category_1"),
    ),
    HaloResource(
        "client-prepays",
        "/ClientPrepay",
        # Sweep 2026-10-02: envelope 'prepay', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "description", "date", "expirydate", "invoicedate", "client_id"),
        list_key="prepay",
    ),
    HaloResource(
        "consignments",
        "/Consignment",
        # Sweep 2026-10-02: envelope 'consignments', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "date", "note", "address", "is_return", "salesorder_id"),
        list_key="consignments",
    ),
    HaloResource(
        "cost-centres",
        _EP_CostCentres,
        # Sweep 2026-10-02: envelope '<bare array>', 3 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "addr1", "addr2", "addr3", "addr4"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_CostCentres,
        update_endpoint=_EP_CostCentres,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name"),
    ),
    HaloResource(
        "currencies",
        "/Currency",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "last_updated", "code", "conversion_rate", "symbol"),
    ),
    HaloResource(
        "custom-buttons",
        "/CustomButton",
        # Sweep 2026-10-02: envelope '<bare array>', 2 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "type",
            "access_control",
            "access_control_level",
            "button_visibility_ac",
        ),
    ),
    HaloResource(
        "custom-queries",
        "/CustomQuery",
        # Sweep 2026-10-02: envelope '<bare array>', 2 rows, GET/{id} -> 400 (route-verified)
        # POST is documented in the spec but dead on 2.250.77 (2026-11-12):
        # every `{sql_script, run:true}` body answers 201 with
        # run_result.success=false and "Object reference not set to an instance
        # of an object", and the read surface only exposes id/top_max. Do not
        # promote a run/write command here; ad-hoc SQL lives at `reports sql`.
        table_fields=("id", "top_max"),
    ),
    HaloResource(
        "custom-integrations",
        _EP_CustomIntegration,
        # Promoted from raw ("outbound integration definitions... plumbing")
        # on live evidence: create {name} -> GET verify -> DELETE clean on the
        # trial (scripts/integration_create_probe.py, 2026-10-05; id15).
        # The document = auth config (authorizationtype/granttype/urls/scope/
        # bearer*/jwt/resourcebaseurl with {{vars}}) + access_control and
        # headers_to_sign on detail. Runbook definitions are NOT part of this
        # document - they live at /Webhook with type=1 (see the webhooks
        # entry + scripts/runbook_build_probe.py; the earlier "endpoint-
        # absent" claim was a guess-path artifact, corrected 2026-10-05).
        table_fields=("id", "name", "authorizationtype", "granttype"),
        create_endpoint=_EP_CustomIntegration,
        update_endpoint=_EP_CustomIntegration,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "authorizationtype", "granttype"),
    ),
    HaloResource(
        "custom-integration-methods",
        _EP_CustomIntegrationMethod,
        # Cascade round-trip proven on the trial (2026-10-05): create
        # {integration_id, name, path, method} against a probe integration
        # (id15 -> method id57), GET verify, DELETE reverse. Method detail
        # carries the runbook building material: body_mappings, headers,
        # output_variables, uri_params (values ride as a nested list).
        table_fields=("id", "integration_id", "name", "path", "method"),
        create_endpoint=_EP_CustomIntegrationMethod,
        update_endpoint=_EP_CustomIntegrationMethod,
        required_create_fields=("integration_id", "name", "path", "method"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "integration_id", "name", "path", "method"),
    ),
    HaloResource(
        "runbook-variable-groups",
        "/IntegrationRunbookVariableGroup",
        # GET-only in the spec (no POST): the runbook variable palette
        # ({value,label} rows - e.g. "faults" / "Ticket Variables"). Live45
        # rows on the trial (scripts/integration_family_probe.py).
        table_fields=("value", "label"),
        supports_get=True,
    ),
    HaloResource(
        "custom-tables",
        _EP_CustomTable,
        # Sweep 2026-10-02: envelope '<bare array>', 31 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "clear_on_close",
            "columns",
            "customextratableid",
            "customtable_orderby",
        ),
        # Writes: PROVEN full CUD on the dev trial (create -> verify ->
        # update -> delete, dev_write_results.json; scripts/
        # custom_tables_full.py + matrix probes 2026-10-05). Rules learned:
        # - names reject hyphens ("Invalid Name"; alnum only);
        # - db_name is SERVER-derived ("CT"+name): resend it on update and
        #   the server rejects with "Invalid Name" - updates use the minimal
        #   proven shape {id, name};
        # - data rows: POST /CustomTable [{id, _add_rows: [{...}]}] works
        #   (PS-module recipe, live-proven); row READ-back is not in the
        #   detail response (open question, recorded).
        # Required = the primary display column (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_CustomTable,
        update_endpoint=_EP_CustomTable,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "table_type", "data_entry_type"),
    ),
    HaloResource(
        "dashboard-links",
        "/DashboardLinks",
        # Sweep 2026-10-02: envelope 'dashboards', 26 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "allow_anonymous",
            "dashboard_theme_override",
            "display_type",
            "guid",
        ),
        list_key="dashboards",
    ),
    HaloResource(
        "database-lookups",
        "/DatabaseLookup",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "active", "agent_id", "client_id", "allowmultipleresults"),
    ),
    HaloResource(
        "distribution-lists",
        "/DistributionLists",
        # Sweep 2026-10-02: envelope 'distributionlists', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "desc", "dynamic_members", "email_field", "entity"),
        list_key="distributionlists",
    ),
    HaloResource(
        "email-address-books",
        "/EmailAddressBook",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows. No GET /EmailAddressBook/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "name", "customer_id", "display", "email_address"),
    ),
    HaloResource(
        "email-rules",
        "/EmailRule",
        # Sweep 2026-10-02: envelope '<bare array>', 8 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "enabled", "2useendofline", "3useendofline", "3useticketuser"),
    ),
    HaloResource(
        "email-stores",
        "/EmailStore",
        # Sweep 2026-10-02: envelope '<bare array>', 80 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "datecreated", "dateemailed", "client_id", "mailbox_id", "ref"),
    ),
    HaloResource(
        "events",
        "/Event",
        # Sweep 2026-10-02: envelope 'events', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "description",
            "status",
            "type",
            "last_attempt_date",
            "next_retry_date",
        ),
        list_key="events",
    ),
    HaloResource(
        "event-rules",
        "/EventRule",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "active", "algorithm", "alwayscreatenew", "assetmatchingtype"),
    ),
    HaloResource(
        "faq-lists",
        _EP_FAQLists,
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "description", "name", "group_id", "type", "allow_indexing"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_FAQLists,
        update_endpoint=_EP_FAQLists,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "description", "group_id"),
    ),
    HaloResource(
        "feeds",
        "/Feed",
        # Sweep 2026-10-02: envelope 'feed', 1 rows. No GET /Feed/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "datetime", "agent_id", "note", "content_id1", "content_id2"),
        list_key="feed",
        # /Feed is an activity stream, not a pager: page numbers are ignored
        # (page2 = page1 verbatim, page_size ignored - proven), while count /
        # older_than_id are documented in the spec and proven live to walk
        # disjoint windows. Walk the cursor instead of looping pages.
        cursor_paging=True,
    ),
    HaloResource(
        "feedbacks",
        "/Feedback",
        # Sweep 2026-10-02: envelope '<bare array>', 35086 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "date", "comment", "feedback_faultid", "score", "score_band"),
    ),
    HaloResource(
        "fields",
        _EP_Field,
        # Sweep 2026-10-02: envelope '<bare array>', 32 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "inactiveupdatetype",
            "moveupdatedefault",
            "moveupdatetype",
            "validate",
        ),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - create+update fired live on the dev trial 2026-10-03; delete server-blocked; verification: live-dev-partial; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Field,
        update_endpoint=_EP_Field,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "kind", "mandatory"),
    ),
    HaloResource(
        "field-groups",
        _EP_FieldGroup,
        # Sweep 2026-10-02: envelope '<bare array>', 38 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "restrictupdate",
            "group_visibility_conditions",
            "guid",
            "header",
        ),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_FieldGroup,
        update_endpoint=_EP_FieldGroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "header", "restrictread"),
    ),
    HaloResource(
        "field-infos",
        _EP_FieldInfo,
        # Sweep 2026-10-02: envelope '<bare array>', 430 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "copytochildonupdate",
            "defaultdate",
            "addunknown",
            "calculation",
        ),
        # Writes: spec-verified POST + DELETE /{id} - create NOT yet proven:
        # the custom-table link stays opaque after8 candidate shapes
        # (scripts/custom_tables_full.py,2026-10-05: customextratableid as
        # int (fresh CT-derived id and legacy ids), table_id+table_guid+
        # table_name trio, table_guid alone, customextratableid=guid) - all
        # "No matching custom table"; no trial field-info carries a nonzero
        # link. verification: spec; evidence: dev_write_results.json.
        # Required = the primary display column (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_FieldInfo,
        update_endpoint=_EP_FieldInfo,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "inputtype", "hint"),
    ),
    HaloResource(
        "holidays",
        _EP_Holiday,
        # Sweep 2026-10-02: envelope '<bare array>', 492 rows; GET/{id} -> 500
        # (route alive - the probe token crashed the server handler), so the
        # detail route is kept but is known-broken for odd ids.
        table_fields=("id", "name", "date", "end_date", "agent_id", "agent_name"),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Holiday,
        update_endpoint=_EP_Holiday,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "date", "duration"),
    ),
    HaloResource(
        "incoming-webhook-attempts",
        "/IncomingWebhookAttempt",
        # Sweep 2026-10-02: envelope 'attempts', 105 rows. No GET /IncomingWebhookAttempt/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "status", "attemptdate", "errormessage", "relatedid"),
        list_key="attempts",
    ),
    HaloResource(
        "invoice-changes",
        "/InvoiceChange",
        # Sweep 2026-10-02: envelope 'changehistory', 1 rows. No GET /InvoiceChange/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=(
            "id",
            "datetime",
            "field_id",
            "field_name",
            "invoice_detail_prorata_id",
            "invoice_detail_quantity_id",
        ),
        list_key="changehistory",
    ),
    HaloResource(
        "item-groups",
        _EP_ItemGroup,
        # Sweep 2026-10-02: envelope '<bare array>', 10 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "category", "type", "add_all_group_items_quote", "allow_users"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_ItemGroup,
        update_endpoint=_EP_ItemGroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "category", "type"),
    ),
    HaloResource(
        "item-stocks",
        _EP_ItemStock,
        # Sweep 2026-10-02: envelope 'itemstock', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "date", "cost", "item_assettype_id", "item_id", "item_name"),
        list_key="itemstock",
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (create+update fired live on the dev trial 2026-10-03; delete server-blocked; verification: live-dev-partial; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_ItemStock,
        update_endpoint=_EP_ItemStock,
        required_create_fields=("item_id",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "item_id", "item_name", "cost"),
    ),
    HaloResource(
        "item-stock-histories",
        "/ItemStockHistory",
        # Sweep 2026-10-02: envelope 'changehistory', 1 rows, GET/{id} -> 404 (route-verified)
        table_fields=("id", "date", "note", "asset_id", "consignment_id", "item_id"),
        list_key="changehistory",
    ),
    HaloResource(
        "journeys",
        "/Journey",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "description", "type", "startdate", "actionnumber", "faultid"),
    ),
    HaloResource(
        "licence-changes",
        "/LicenceChange",
        # Sweep 2026-10-02: envelope 'changes', 1 rows. No GET /LicenceChange/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "datetime", "field_id", "field_name", "licence_id", "new_value"),
        list_key="changes",
    ),
    HaloResource(
        "notifications",
        "/Notification",
        # Sweep 2026-10-02: envelope '<bare array>', 12 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "agent_id", "agent_name", "acknowledge_type", "colour"),
    ),
    HaloResource(
        "notification-messages",
        "/NotificationMessage",
        # Sweep 2026-10-02: envelope '<bare array>', 106 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "guid"),
    ),
    HaloResource(
        "organisations",
        _EP_Organisation,
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "email",
            "address",
            "all_user_faqlists_allowed",
            "bank_details_line_1",
        ),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Organisation,
        update_endpoint=_EP_Organisation,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "address", "phone"),
    ),
    HaloResource(
        "pdf-templates",
        _EP_PdfTemplate,
        # Sweep 2026-10-02: envelope '<bare array>', 21 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "colour", "colour_type", "config_source_type"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_PdfTemplate,
        update_endpoint=_EP_PdfTemplate,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "type", "colour"),
    ),
    HaloResource(
        "products",
        _EP_Product,
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "devops_details_id",
            "release_count",
            "third_party_id",
            "third_party_name",
        ),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Product,
        update_endpoint=_EP_Product,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "third_party_name", "release_count"),
    ),
    HaloResource(
        "purchase-orders",
        "/PurchaseOrder",
        # Sweep 2026-10-02: envelope 'purchaseorders', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "approvaldatetime",
            "date",
            "date_published",
            "est_delivery_date",
            "client_name",
        ),
        list_key="purchaseorders",
    ),
    HaloResource(
        "qualifications",
        _EP_Qualification,
        # Sweep 2026-10-02: envelope '<bare array>', 2 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "criteria", "guid", "mustmatch", "weight"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Qualification,
        update_endpoint=_EP_Qualification,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "criteria", "weight"),
    ),
    HaloResource(
        "release-types",
        _EP_ReleaseType,
        # Sweep 2026-10-02: envelope '<bare array>', 4 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "releasenoteset"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_ReleaseType,
        update_endpoint=_EP_ReleaseType,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "releasenoteset"),
    ),
    HaloResource(
        "roles",
        "/Roles",
        # Sweep 2026-10-02: envelope '<bare array>', 11 rows, GET/{id} -> 404 (route-verified)
        table_fields=("id", "name", "id_int", "notes"),
    ),
    HaloResource(
        "sales-mailboxes",
        "/SalesMailbox",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "_exchangecodefortoken", "applicationid", "authorized"),
    ),
    HaloResource(
        "sales-mailbox-details",
        "/SalesMailboxDetail",
        # Sweep 2026-10-02: envelope '<bare array>', 8 rows. No GET /SalesMailboxDetail/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=(
            "id",
            "name",
            "enableautomatching",
            "google_authorized",
            "lasterror",
            "lastsync",
        ),
    ),
    HaloResource(
        "sales-orders",
        "/SalesOrder",
        # Sweep 2026-10-02: envelope 'salesorders', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "date", "datereceived", "client_id", "client_name", "accountsref"),
        list_key="salesorders",
    ),
    HaloResource(
        "schedules",
        "/Schedule",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "subject",
            "type",
            "enddate",
            "monthlyrecurrencespecificdateinterval",
            "startdate",
        ),
    ),
    HaloResource(
        "schedule-occurrences",
        "/ScheduleOccurrence",
        # Sweep 2026-10-02: envelope 'occurrences', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "description",
            "status",
            "creation_date",
            "date_processed",
            "last_attempt_date",
        ),
        list_key="occurrences",
    ),
    HaloResource(
        "services",
        _EP_Service,
        # Sweep 2026-10-02: envelope 'services', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "asset_count",
            "assettype_id",
            "business_owner_cab_id",
            "business_owner_id",
        ),
        list_key="services",
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_Service,
        update_endpoint=_EP_Service,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "asset_count", "business_owner_id"),
    ),
    HaloResource(
        "service-categories",
        _EP_ServiceCategory,
        # Sweep 2026-10-02: envelope '<bare array>', 6 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "summary", "guid", "icon", "important"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_ServiceCategory,
        update_endpoint=_EP_ServiceCategory,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "summary", "important"),
    ),
    HaloResource(
        "service-request-details",
        "/ServiceRequestDetails",
        # Sweep 2026-10-02: envelope 'data', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "allow_all_items",
            "allow_item_bundles",
            "allowed_item_bundles",
            "allowed_item_groups",
            "allowed_items",
        ),
        list_key="data",
    ),
    HaloResource(
        "service-restrictions",
        "/ServiceRestriction",
        # Sweep 2026-10-02: envelope '<bare array>', 11 rows. No GET /ServiceRestriction/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "type", "allow_access", "data_id", "data_name", "service_category_id"),
    ),
    HaloResource(
        "stock-bins",
        _EP_StockBin,
        # Sweep 2026-10-02: envelope '<bare array>', 14 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "dont_add_to_order", "parent_id", "parent_name", "sequence"),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_StockBin,
        update_endpoint=_EP_StockBin,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "parent_id", "sequence"),
    ),
    HaloResource(
        "stock-traces",
        "/StockTrace",
        # Sweep 2026-10-02: envelope 'results', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "summary", "agent_id", "agent_name", "action_id", "item_id"),
        list_key="results",
    ),
    HaloResource(
        "taxes",
        "/Tax",
        # Sweep 2026-10-02: envelope '<bare array>', 18 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "value", "code", "is_composite", "kashflow_tenant_id"),
    ),
    HaloResource(
        "templates",
        "/Template",
        # Sweep 2026-10-02: envelope 'stdrequests', 592 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "summary", "group_id", "type", "end_date"),
        list_key="stdrequests",
    ),
    HaloResource(
        "ticket-approvals",
        "/TicketApproval",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "type", "dateapproved", "datetime", "lastreminderdatetime", "agent_id"),
    ),
    HaloResource(
        "ticket-areas",
        _EP_TicketArea,
        # Sweep 2026-10-02: envelope '<bare array>', 3 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "agents_with_no_tickets_display_type",
            "allow_ticket_type_selection",
            "area_use",
            "default_columns_id",
        ),
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_TicketArea,
        update_endpoint=_EP_TicketArea,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "area_use", "default_columns_id"),
    ),
    HaloResource(
        "ticket-rules",
        "/TicketRules",
        # Sweep 2026-10-02: envelope '<bare array>', 21 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "active", "group_id", "batch_size", "batch_sleep"),
    ),
    HaloResource(
        "ticket-type-fields",
        "/TicketTypeField",
        # Sweep 2026-10-02: envelope '<bare array>', 923 rows. No GET /TicketTypeField/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=(
            "id",
            "copytochildonupdate",
            "restrictupdate",
            "copytochild",
            "copytorelated",
            "enduseraction",
        ),
    ),
    HaloResource(
        "to-do-groups",
        _EP_ToDoGroup,
        # Sweep 2026-10-02: envelope 'data', 33 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "text", "client_name"),
        list_key="data",
        # Writes: spec-verified POST + DELETE /{id}; fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required set = the primary display
        # field - the spec declares no required fields anywhere (house
        # assumption, commented as such per the `agents` precedent).
        create_endpoint=_EP_ToDoGroup,
        update_endpoint=_EP_ToDoGroup,
        required_create_fields=("text",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "text", "client_name"),
    ),
    HaloResource(
        "user-changes",
        "/UserChange",
        # Sweep 2026-10-02: envelope 'changes', 1 rows. No GET /UserChange/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=("id", "datetime", "customfield_id", "field_id", "field_name", "new_client"),
        list_key="changes",
    ),
    HaloResource(
        "user-roles",
        "/UserRoles",
        # Sweep 2026-10-02: envelope '<bare array>', 5 rows, GET/{id} -> 400 (route-verified)
        table_fields=(
            "id",
            "name",
            "allowviewclientdocs",
            "allowviewsitedocs",
            "canaccesscatalog",
            "canaccessinvoices",
        ),
    ),
    HaloResource(
        "view-columns",
        "/ViewColumns",
        # Sweep 2026-10-02: envelope '<bare array>', 26 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "agent_id", "guid", "team_id"),
    ),
    HaloResource(
        "view-filters",
        "/ViewFilter",
        # Sweep 2026-10-02: envelope '<bare array>', 27 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "agent_id", "guid", "sys_id"),
    ),
    HaloResource(
        "view-list-groups",
        "/ViewListGroup",
        # Sweep 2026-10-02: envelope '<bare array>', 7 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "type", "collapsed", "sequence"),
    ),
    HaloResource(
        "view-lists",
        "/ViewLists",
        # Sweep 2026-10-02: envelope '<bare array>', 58 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "group", "type", "agent_id", "column_profile_id"),
    ),
    HaloResource(
        "workflows",
        _EP_Workflow,
        # Sweep 2026-10-02 said "GET/{id} -> 400" - corrected live2026-10-03:
        # GET /Workflow/{id} answers200 bare and404 for missing ids (the400
        # was a bad-id artifact). WRITES PROMOTED on a full round-trip
        # (scripts/workflow_create_probe.py): sanitized in-box document
        # (KB Draft id18: strip top id/guid, stage id/guid/translations, step
        # guid/fdid, action id/flow_id; repoint flow_ids to0; force
        # active=false to stay inert) POSTed as a one-element array ->
        # created id19 -> GET verified -> DELETE verified gone.
        # POST-with-id = UPDATE (house convention), so creates must strip id.
        table_fields=("id", "name", "active", "guid", "notinuse"),
        create_endpoint=_EP_Workflow,
        update_endpoint=_EP_Workflow,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "active"),
    ),
    HaloResource(
        "workflow-targets",
        "/WorkflowTarget",
        # Sweep 2026-10-02: envelope '<bare array>', 4 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "name", "end_stage_id", "end_stage_name", "end_steps", "flow_id"),
    ),
    HaloResource(
        "formattedemails",
        "/formattedemail",
        # Sweep 2026-10-02: envelope '<bare array>', 1 rows, GET/{id} -> 400 (route-verified)
        table_fields=("id", "subject", "dateopened", "timeopened", "customer", "agent"),
    ),
    HaloResource(
        "workflowsteps",
        "/workflowstep",
        # Sweep 2026-10-02: envelope '<bare array>', 206 rows. No GET /workflowstep/{id} in spec -> supports_get False
        supports_get=False,
        table_fields=(
            "id",
            "name",
            "actions",
            "allow_all_statuses",
            "allowed_statuses",
            "auto_action",
        ),
    ),
    HaloResource(
        "webhooks",
        _EP_Webhook,
        aliases=("webhook",),
        # Runbooks are THIS endpoint with type=1 (decoded from the trial's
        # config SPA: the Integration Runbooks page loads endpoint "Webhook"
        # with params.type=1, and "Import from JSON" posts {...steps,
        # _is_new:true}). Full CUD round-trip proven on the trial
        # (scripts/runbook_build_probe.py, 2026-10-05): create {name, type:1,
        # steps:[]} -> GET verify (in the type=1 list) -> update {id, name} ->
        # DELETE clean; the UI-exact import (export doc -> sanitize steps:
        # id/fdid/chatprofile_id -> null, actions/step_conditions likewise ->
        # POST) carried 4/4 steps with the source intact.
        # Conditional validation: type=0 (ordinary webhook) demands a valid
        # url; type=1 does not (bare {name} -> "Please enter a valid URL").
        # Execution stays POST /Automation/{runbookId}; the variable palette
        # stays runbook-variable-groups (GET-only).
        table_fields=("id", "name", "type", "url", "active"),
        create_endpoint=_EP_Webhook,
        update_endpoint=_EP_Webhook,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "type", "url", "active"),
    ),
    HaloResource(
        "workdays",
        _EP_Workday,
        aliases=("workday",),
        table_fields=("id", "name"),
        # Writes: spec-verified POST + DELETE /{id} (fired live on the dev trial 2026-10-03 at the
        # tenant - fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = the primary display
        # column observed on live rows (house assumption: the spec
        # declares no required fields anywhere).
        create_endpoint=_EP_Workday,
        update_endpoint=_EP_Workday,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "start", "end", "alldayssame"),
    ),
    HaloResource(
        "software-licences",
        "/SoftwareLicence",
        aliases=("software-licence", "software-licenses", "software-license"),
        table_fields=("id", "name", "client_name"),
    ),
    HaloResource(
        "crm-notes",
        _EP_CRMNote,
        aliases=("crm-note",),
        # Live-verified 2026-09-30: envelope {"actions": [...], "record_count": N};
        # GET /CRMNote/14630 -> 200. Unfiltered list returns 0 records (a scope
        # filter such as toplevel_id is required); `count` is honored (default
        # 50) but page_no/pageinate/page_size are IGNORED by Halo. Since 1.8.0
        # the generic list loop detects the repeated page, never appends it,
        # recovers with one count fetch bounded by the caller's record/page
        # ceilings, and reports `paging_ignored` in the payload (issue #24,
        # live-verified: 133 of 133 distinct with an unbounded --all request).
        # --param count=<total> remains the manual workaround.
        # table_fields corrected: live rows carry `datetime`, never `date`.
        # POST/DELETE are fired live on the dev trial 2026-10-03 (no write authorization)
        # -> writes stay verification: spec.
        table_fields=("id", "client_id", "datetime", "who_agentid", "note"),
        list_key="actions",
        create_endpoint=_EP_CRMNote,
        update_endpoint=_EP_CRMNote,
        # The spec declares NO required fields (AreaNote schema has no
        # `required`). Only the content is enforced: the anchor is polymorphic
        # (client_id, supplier_id, quote_id, invoice_id, ...), so requiring
        # client_id would wrongly block supplier/quote notes - same semantic-
        # narrowing concern documented on `contracts`.
        required_create_fields=("note",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "client_id", "supplier_id", "datetime", "who", "note"),
    ),
    HaloResource("top-levels", "/TopLevel", aliases=("top-level",), table_fields=("id", "name")),
    HaloResource(
        "expenses",
        "/Expense",
        aliases=("expense",),
        table_fields=("id", "agent_name", "date", "value"),
        # No item route: Halo has no GET /Expense/{id} (probed 2026-09-29 — /Expense/1
        # and /Expense/0 both 404 while /Expense answers 403, and the official spec
        # documents only the collection). A `get` subcommand could only 404.
        supports_get=False,
    ),
    HaloResource(
        "timesheets",
        "/Timesheet",
        aliases=("timesheet",),
        table_fields=("id", "agent_name", "date", "hours"),
    ),
    HaloResource(
        "attachments",
        "/Attachment",
        aliases=("attachment",),
        table_fields=("id", "filename", "ticket_id"),
        # Nested routes verified against the live tenant (2026-09-28): a malformed
        # id answers 400 (route matched, id failed validation) while the known-missing
        # control also answers 400 via the {id} template — literal routes (e.g.
        # /Attachment/image) answer 404 when no record matches. The tenant has zero
        # attachments, so {id} reads are route-verified but data-unverified.
        operations=(
            ResourceOperation(
                "get-document",
                "GET",
                "/Attachment/document/{id}",
                args=("id",),
                summary="Fetch a document attachment by id",
                verification="route-verified",
            ),
            ResourceOperation(
                "delete-document",
                "DELETE",
                "/Attachment/document/{id}",
                args=("id",),
                summary="Delete a document attachment by id",
                verification="live-dev",
            ),
            ResourceOperation(
                "list-images",
                "GET",
                "/Attachment/image",
                summary="List image attachments; 404 when the tenant has none",
                verification="live:404",
            ),
            ResourceOperation(
                "upload-image",
                "POST",
                "/Attachment/image",
                multipart=True,
                summary="Upload an image (multipart form field 'file' per spec)",
                verification="live-dev",
            ),
            ResourceOperation(
                "get-image",
                "GET",
                "/Attachment/image/{id}",
                args=("id",),
                summary="Fetch an image attachment by id",
                verification="route-verified",
            ),
            ResourceOperation(
                "delete-image",
                "DELETE",
                "/Attachment/image/{id}",
                args=("id",),
                summary="Delete an image attachment by id",
            ),
            ResourceOperation(
                "get-nhserver",
                "GET",
                "/Attachment/nhserver/{id}",
                args=("id",),
                summary="Fetch an nhserver attachment by id",
                verification="route-verified",
            ),
            ResourceOperation(
                "presign-url",
                "POST",
                "/Attachment/GetS3PresignedURL",
                body=True,
                summary="Request an S3 presigned upload URL",
            ),
            ResourceOperation(
                "presign-complete",
                "POST",
                "/Attachment/PresignedURLUploadComplete",
                body=True,
                summary="Mark a presigned upload as complete",
            ),
            ResourceOperation(
                "create-document",
                "POST",
                "/Attachment/document",
                body=True,
                summary="Create a document attachment from a JSON body",
                verification="live-dev",
            ),
        ),
    ),
    HaloResource(
        "area-request-types",
        "/AreaRequestType",
        aliases=("area-request-type",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "audits",
        "/Audit",
        aliases=("audit",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 404 (route alive).
        table_fields=("id",),
        list_key="audit",
    ),
    HaloResource(
        "bulk-emails",
        "/BulkEmail",
        aliases=("bulk-email",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="results",
    ),
    HaloResource(
        "cab-members",
        "/CABMember",
        aliases=("cab-member",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "cab-roles",
        "/CABRole",
        aliases=("cab-role",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "crm-note-replies",
        _EP_CRMNoteReply,
        aliases=("crm-note-reply",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - never fired at the
        # tenant (verification: spec). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_CRMNoteReply,
        update_endpoint=_EP_CRMNoteReply,
        required_create_fields=("note",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "note", "parent_id", "agent_id"),
    ),
    HaloResource(
        "csp-consumption-data",
        "/CSPConsumptionData",
        aliases=("csp-consumption",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="data",
    ),
    HaloResource(
        "csv-templates",
        "/CSVTemplate",
        aliases=("csv-template",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "call-events",
        "/CallEvent",
        aliases=("call-event",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="callevents",
    ),
    HaloResource(
        "certificates",
        _EP_Certificate,
        aliases=("certificate",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - never fired at the
        # tenant (verification: spec). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_Certificate,
        update_endpoint=_EP_Certificate,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "issuer", "subject", "thumbprint"),
    ),
    HaloResource(
        "change-calendars",
        "/ChangeCalendar",
        aliases=("change-calendar",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        list_key="appointments",
        supports_get=False,
    ),
    HaloResource(
        "confirm-closures",
        "/ConfirmClosure",
        aliases=("confirm-closure",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "contact-groups",
        _EP_Contactgroup,
        aliases=("contact-group",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required fields are house choices
        # from the POST schema's own properties (spec declares required:
        # [] everywhere); tests bind them there. Promoted by the
        # tackle-the-25 decision pass (2026-10-02).
        create_endpoint=_EP_Contactgroup,
        update_endpoint=_EP_Contactgroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "allowall", "ownerunum"),
    ),
    HaloResource(
        "contact-group-contacts",
        _EP_Contactgroupcontact,
        aliases=("contact-group-contact",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - never fired at the
        # tenant (verification: spec). Required fields are house choices
        # from the POST schema's own properties (spec declares required:
        # [] everywhere); tests bind them there. Promoted by the
        # tackle-the-25 decision pass (2026-10-02).
        create_endpoint=_EP_Contactgroupcontact,
        update_endpoint=_EP_Contactgroupcontact,
        required_create_fields=("ccgid", "cuid"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "ccgid", "cuid", "name", "emailaddress"),
    ),
    HaloResource(
        "contract-rules",
        "/ContractRule",
        aliases=("contract-rule",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "contract-schedules",
        "/ContractSchedule",
        aliases=("contract-schedule",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "contract-schedule-plans",
        _EP_ContractSchedulePlan,
        aliases=("contract-schedule-plan",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - never fired at the
        # tenant (verification: spec). Required fields are house choices
        # from the POST schema's own properties (spec declares required:
        # [] everywhere); tests bind them there. Promoted by the
        # tackle-the-25 decision pass (2026-10-02).
        create_endpoint=_EP_ContractSchedulePlan,
        update_endpoint=_EP_ContractSchedulePlan,
        required_create_fields=("contract_id", "subject"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "contract_id", "subject", "date", "agent_id", "hours"),
    ),
    HaloResource(
        "device-licences",
        "/DeviceLicence",
        aliases=("device-licence",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "distribution-list-logs",
        "/DistributionListsLog",
        aliases=("distribution-list-log",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="distributionlistslog",
    ),
    HaloResource(
        "downtimes",
        "/Downtime",
        aliases=("downtime",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="downtime",
        operations=(
            ResourceOperation(
                name="downtime-calendar",
                method="GET",
                path="/Downtime/DowntimeCalendar",
                summary="Downtime calendar entries (route live 200; empty on this tenant)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "email-template-variables",
        _EP_EmailTemplateVariable,
        aliases=("email-template-variable",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_EmailTemplateVariable,
        update_endpoint=_EP_EmailTemplateVariable,
        required_create_fields=("variable",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "variable", "text", "emailtemplate_id"),
    ),
    HaloResource(
        "historical-ticket-volumes",
        "/HistoricalTicketVolumes",
        aliases=("historical-ticket-volume",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="historicalticketvolumes",
    ),
    HaloResource(
        "invoice-detail-prorata",
        "/InvoiceDetailProRata",
        aliases=("prorata-invoice-detail",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        list_key="prorata",
        supports_get=False,
    ),
    HaloResource(
        "mail-campaign-logs",
        "/MailCampaignLog",
        aliases=("mail-campaign-log",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="mailcampaignlog",
    ),
    HaloResource(
        "meter-readings",
        "/MeterReading",
        aliases=("meter-reading",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="readings",
    ),
    HaloResource(
        "escalation-messages",
        "/Notifications",
        aliases=("escalation-message",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 14 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="notifications",
    ),
    HaloResource(
        "powershell-scripts",
        "/PowerShellScript",
        aliases=("powershell-script",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "powershell-script-criteria",
        "/PowerShellScriptCriteria",
        aliases=("powershell-script-criterion",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 11 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "powershell-script-processing",
        "/PowerShellScriptProcessing",
        aliases=("powershell-script-queue",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 14 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="actions",
    ),
    HaloResource(
        "product-branches",
        "/ProductBranch",
        aliases=("product-branch",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 11 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "product-components",
        _EP_ProductComponent,
        aliases=("product-component",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 11 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). Required = primary field from the
        # POST schema (spec declares required: [] everywhere).
        create_endpoint=_EP_ProductComponent,
        update_endpoint=_EP_ProductComponent,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "active", "devops_details_id"),
    ),
    HaloResource(
        "publish-profiles",
        "/PublishProfiles",
        aliases=("publish-profile",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "recurring-items",
        "/RecurringItem",
        aliases=("recurring-item",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "release-note-groups",
        _EP_ReleaseNoteGroup,
        aliases=("release-note-group",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_ReleaseNoteGroup,
        update_endpoint=_EP_ReleaseNoteGroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "releasenote"),
    ),
    HaloResource(
        "release-pipelines",
        _EP_ReleasePipeline,
        aliases=("release-pipeline",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="releasepipelines",
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_ReleasePipeline,
        update_endpoint=_EP_ReleasePipeline,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "active", "devops_pipeline_id"),
    ),
    HaloResource(
        "remote-sessions",
        "/RemoteSession",
        aliases=("remote-session",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="remotesessions",
    ),
    HaloResource(
        "report-repositories",
        "/ReportRepository",
        aliases=("report-repository",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 14 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        operations=(
            ResourceOperation(
                name="report-categories",
                method="GET",
                path="/ReportRepository/ReportCategories",
                summary="Report categories (route live 200; empty on this tenant)",
                verification="live",
            ),
        ),
    ),
    HaloResource(
        "resource-types",
        "/ResourceType",
        aliases=("resource-type",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 404 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "saved-forecasts",
        "/SavedForecast",
        aliases=("saved-forecast",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="savedforecasts",
    ),
    HaloResource(
        "service-availabilities",
        "/ServiceAvailability",
        aliases=("service-availability",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="serviceavailability",
    ),
    HaloResource(
        "service-statuses",
        "/ServiceStatus",
        aliases=("service-status",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 14 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 404 (route alive).
        table_fields=("id",),
        list_key="service_status",
    ),
    HaloResource(
        "single-sign-on-attempts",
        "/SingleSignOnAttempt",
        aliases=("single-sign-on-attempt",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="attempts",
    ),
    HaloResource(
        "software-licence-roles",
        "/SoftwareLicenceRole",
        aliases=("software-licence-role",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 11 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "supplier-contracts",
        "/SupplierContract",
        aliases=("supplier-contract",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 13 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="contracts",
    ),
    HaloResource(
        "tax-rules",
        "/TaxRule",
        aliases=("tax-rule",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "ticket-type-groups",
        _EP_TicketTypeGroup,
        aliases=("ticket-type-group",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_TicketTypeGroup,
        update_endpoint=_EP_TicketTypeGroup,
        required_create_fields=("name",),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "name", "intent"),
    ),
    HaloResource(
        "timeslots",
        "/Timeslot",
        aliases=("timeslot",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 11 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "to-dos",
        _EP_ToDo,
        aliases=("to-do",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        # NOTE: the API's own /ToDo table is empty here; the operator-facing
        # Halo todos are Appointment rows with is_task - use
        # `halocli todo list` (server-side tasksonly/hidecompleted paging).
        table_fields=("id",),
        supports_get=False,
        # Writes: spec-verified POST (POST-only: the spec offers no DELETE /{id}) - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_ToDo,
        update_endpoint=_EP_ToDo,
        required_create_fields=("ticket_id", "text"),
        required_update_fields=("id",),
        write_preview_fields=("id", "ticket_id", "text", "group_id", "done"),
    ),
    HaloResource(
        "transcription-stores",
        "/TranscriptionStore",
        aliases=("transcription-store",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
    ),
    HaloResource(
        "xtype-roles",
        "/XtypeRole",
        aliases=("xtype-role",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 12 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # no GET /{id} route in spec -> list-only.
        table_fields=("id",),
        supports_get=False,
    ),
    HaloResource(
        "csp-invoices",
        "/cspinvoice",
        aliases=("csp-invoice",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        list_key="data",
    ),
    HaloResource(
        "item-suppliers",
        _EP_itemsupplier,
        aliases=("item-supplier",),
        # Route-verified 2026-10-02 (scripts/get_backlog_probes.py passes
        # 1+2): GET answered 200 across 10 attempts (documented +
        # scope params, truly bare, count=100) but the tenant holds no rows,
        # and the vendored spec ships no response schema - so table_fields
        # stays id-only until a populated tenant yields column evidence.
        # GET /{id} -> 400 (route alive).
        table_fields=("id",),
        # Writes: spec-verified POST + DELETE /{id} - fired live on the dev trial 2026-10-03 at the
        # tenant (fired live on the dev trial 2026-10-03; verification: live-dev; evidence: dev_write_results.json). The spec declares required: []
        # everywhere, so the required set is a commented house choice
        # from the POST schema's own properties (tests bind it there).
        create_endpoint=_EP_itemsupplier,
        update_endpoint=_EP_itemsupplier,
        required_create_fields=("item_id", "supplier_id"),
        required_update_fields=("id",),
        supports_delete=True,
        write_preview_fields=("id", "item_id", "supplier_id", "price", "note"),
    ),
    HaloResource(
        "asset-changes",
        "/AssetChange",
        aliases=("asset-change",),
        # Live 2026-10-02 (probe pass1): envelope changehistory,
        # 1 row(s) with asset_id=1 (a bare call returns 0 - the
        # filter is effectively required for rows). Columns observed on that
        # row (uncapped keys). No GET /{id} route in spec (detail probe
        # 404 = route absent) -> list-only.
        table_fields=(
            "id",
            "asset_id",
            "asset_number",
            "asset_site",
            "customfield_id",
            "datetime",
            "field_desc",
            "field_id",
            "field_name",
            "item_id",
            "new_site",
            "new_value",
            "old_site",
            "old_value",
            "software_id",
            "software_user_id",
            "who",
            "who_id",
        ),
        list_key="changehistory",
        supports_get=False,
    ),
    HaloResource(
        "asset-software",
        "/AssetSoftware",
        aliases=("installed-software",),
        # Live 2026-10-02 (probe pass1): envelope <bare array>,
        # 72 row(s) with device_id=1 (a bare call returns 0 - the
        # filter is effectively required for rows). Columns observed on that
        # row (uncapped keys). No GET /{id} route in spec (detail probe
        # 404 = route absent) -> list-only.
        table_fields=(
            "id",
            "bundledesc",
            "cost",
            "count",
            "did",
            "install_date",
            "licence_id",
            "licence_name",
            "licence_required",
            "moduleid",
            "name",
            "role_id",
            "role_name",
            "snowid",
            "user_id",
            "version",
        ),
        supports_get=False,
    ),
    HaloResource(
        "incoming-emails",
        "/incomingemail",
        aliases=("incoming-email",),
        # Live 2026-10-02 (scripts/evidence_probes.py, 120s budget): envelope
        # "emails",22,440 rows, record_count matches. Quirk: count/page params
        # are IGNORED - the endpoint dumps everything in one response, which is
        # why the15s sweep budget timed out 15/15 (sweep_results keeps that
        # history; probe_results.json carries this probe). The default list
        # ceiling (500) still bounds the output and reports truncated.
        # Writes stay deliberately-raw (mail stance) via op_overrides.
        table_fields=(
            "id",
            "datecreated",
            "from",
            "to",
            "subject",
            "status",
            "outbound",
            "processed",
        ),
        list_key="emails",
        # GET /{id} answers 400 with a probe token = route alive.
    ),
    # --- Backend service monitoring -------------------------------------------
    # Halo's Configuration > Advanced Settings > Backend Service Monitoring
    # tabs, as read surfaces. Live-verified 2026-11-13 against the operator
    # tenant (2.250.x): row keys below are the observed payload shapes, and
    # envelope keys come from the response bodies, not the spec (several of
    # these routes have no documented response schema).
    HaloResource(
        "integrator-logs",
        "/IntegratorLog",
        aliases=("integrator-log",),
        # body: {page_no, page_size, record_count, results}; 0 rows on the
        # operator tenant, so table_fields stay generic.
        table_fields=("id", "date", "status", "module_name", "error"),
        list_key="results",
        supports_get=False,
    ),
    HaloResource(
        "integration-errors",
        "/IntegrationError",
        aliases=("integration-error",),
        # body: {errors: [...], record_count}; live row keys observed.
        table_fields=(
            "id",
            "date",
            "module_name",
            "entity_type",
            "entity_name",
            "error",
        ),
        list_key="errors",
    ),
    HaloResource(
        "integration-requests",
        "/IntegrationRequest",
        aliases=("integration-request",),
        # body: {requests: [...], record_count}; inbound/outbound integrations.
        table_fields=(
            "id",
            "datelogged",
            "isoutgoing",
            "operation",
            "type",
            "resultcode",
            "url",
        ),
        list_key="requests",
    ),
    HaloResource(
        "notification-logs",
        "/NotificationLog",
        aliases=("notification-log",),
        # body is a bare list. 0 rows live, so fields stay generic.
        table_fields=("id", "date", "description", "status", "error"),
        supports_get=False,
    ),
    HaloResource(
        "outgoing-emails",
        "/Outgoingemail",
        aliases=("outgoing-email",),
        # body is a bare list; --param errorsonly=true filters failures.
        # Writes stay deliberately-raw (mail stance) via op_overrides.
        table_fields=("id", "datesent", "to", "subject", "error"),
        supports_get=False,
    ),
)

RESOURCE_BY_NAME = {resource.name: resource for resource in RESOURCES}
RESOURCE_BY_COMMAND = {
    command_name: resource for resource in RESOURCES for command_name in resource.command_names
}


def get_resource(name: str) -> HaloResource:
    try:
        return RESOURCE_BY_COMMAND[name]
    except KeyError as exc:
        raise KeyError(f"Unknown Halo resource: {name}") from exc
