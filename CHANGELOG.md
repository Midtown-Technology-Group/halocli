# Changelog

All notable changes to HaloCLI are documented here.

HaloCLI uses semantic-ish versioning while it is young: patch releases are
small fixes and packaging polish, minor releases may add commands or change
operator workflows, and major releases are reserved for breaking CLI behavior.

## Unreleased

- **HaloCLI no longer retries writes after a server error.** A gateway
  timeout could cause duplicate records or attachments. If the outcome is
  uncertain, check Halo for the change before retrying.
- **`halocli actions delete` can now succeed.** Halo rejects
  `DELETE /Actions/{id}` with a 400 unless the request carries a `ticket_id`
  query parameter, which the command had no way to send. Pass
  `--param ticket_id=<id>`; leaving it out is refused before any network call.
  `delete` accepts `--param key=value` on every resource that supports it (#73).
- **The release script waits out a just-uploaded asset.** Downloads retry a 404
  for up to three minutes, which is what stopped the 1.22.0 release partway.
  `RELEASE.md` now covers running it under a shell with a time limit (#65).
- **The release script waits for its own feed deployment.** It used to accept the
  newest `deploy-feed.yml` run, which right after the winget merge is still the
  previous release's, so the feed check started before the deployment had.

## 1.22.0 - 2026-11-13

- **`halocli monitoring` turns Halo's Backend Service Monitoring tabs into one
  ranked issue list.** `snapshot` reads integration errors, integration
  requests, the Halo Integrator log, schedule occurrences, failed outgoing
  mail, notification logs, bulk mail, mail campaigns, the task-scheduler queue
  document, and `/Health`; `issues` returns only the triage surface. Repeated
  failures collapse into one grouped issue with `count`, `first_seen`,
  `last_seen`, and bounded sample ids, so a retry loop pages once, not 56
  times. `--fail-on-issue` exits 2 for cron/paging wrappers.
- **Per-stream degradation is explicit.** Each tab is attempted independently;
  a route that is missing or broken (for example `/TaskMonitorEvent` answers
  HTTP 500 on 2.250.x) is reported as `unsupported` with a warning instead of
  failing the whole read. `/TaskMonitorEvent` stays out of the registry because
  advertising a command that always 500s is worse than reporting it unavailable.
- **New read resources:** `integrator-logs`, `integration-errors`,
  `integration-requests`, `notification-logs`, and `outgoing-emails`
  (`--param errorsonly=true`). Resend/retry/reprocess stay on `raw`: the
  vendored spec documents no payload for them, so a first-class command would
  be a guess.
- **Integration logs default to oldest-first.** The snapshot requests
  `order=date&orderdesc=true` (or `datelogged`) so a `--since 24h` window
  inspects today's failures instead of a page of 2026-05 rows; pinned by test.
- **Review hardening:** paged streams now walk pages up to `--limit` and report
  truncation against `record_count`; a non-JSON response is a stream error, not
  an empty stream; `message` alone is no longer failure evidence for integrator
  or notification logs; numeric monitoring severity is not guessed (the spec
  defines no ordering); and document staleness uses the snapshot clock so tests
  and replays are deterministic.

## 1.21.0 - 2026-11-12

- **`halocli reports sql "SELECT ..."` runs ad-hoc SQL against the tenant and
  fails loudly.** The README's reporting-API recipe did not hold on Halo
  2.250.77: `_testonly` without `_loadreportonly: true` answers 201 with
  `report.loaded: false`, no `load_error` and no rows, which reads as an empty
  result; `raw POST /Report` exits 0 with the real SQL error buried in the
  body; and `/CustomQuery` answers a null-reference for every statement. The
  new command sends both flags, reads rows from `report.rows[]` and columns
  from the top-level `available_columns[]`, exits 1 on `load_error`, and
  guards SELECT-only (rejecting `--` comments before the round trip).
- **`Invoice` is not a SQL object name here.** Invoices are `INVOICEHEADER` /
  `INVOICEDETAIL`, and the QuickBooks id is `INVOICEHEADER.IHQBOId` — found via
  `INFORMATION_SCHEMA`, so "which Halo invoice holds `qboid = 93328`" is one
  query instead of an id scan. Verified live: `93328`/`93329` are absent while
  neighbours `93325`-`93327` and `93330` are present.
- **Docs now match observation** (`/CustomQuery` marked dead, `/Invoice`
  paging recorded as server-side but benign, CTE/`--`/trailing-`;` limits).
  `POST /Report` is also declared read-only in the registry so capability
  summaries stop advertising an apply gate it never had.

## 1.20.2 - 2026-10-26

- **Release scratch paths are portable.** `scripts/release.py` wrote its
  downloaded MSI/wheel and generated commit message to a hardcoded
  `C:/Users/<name>/AppData/...` directory, so the release tooling (and any test
  touching the dance) could only run on one machine - CI failed with
  `FileNotFoundError` on every leg. Scratch space now comes from
  `tempfile.gettempdir()`, with the directory created before use.



- **The winget re-commit no longer rebases onto a stale local `main`.** Found on
  the 1.20.1 release: `winget_dance` runs `git reset --soft origin/main`, and the
  local clone's `origin/main` still pointed at the *1.19.1* merge, so the signed
  re-commit reintroduced `1.20.0`'s manifests and the pull request conflicted with
  `main` (`mergeable: CONFLICTING`, parent `85e6a19` instead of the 1.20.0 merge).
  The dance now fetches `main` first and refuses to push unless the new commit's
  parent is exactly the tip it fetched - so a stale clone fails loudly instead of
  producing a conflicted PR that looks like a generator problem.
- Evidence: `tests/test_release.py` pins both halves (the fetch happens before the
  soft reset; a divergent parent aborts with "stale base").

## 1.20.1 - 2026-10-26

- **`halocli tickets close` sends `outcome_id`, not the outcome label.** Found by
  reading a ticket back after a live run of 1.20.0: 25 tickets reported
  `applied=25` while every one of them was still in `Pre Process`. Halo accepts an
  action carrying a plain `outcome` string as a *label* and records it without
  applying the outcome's status - the numeric `outcome_id` is what makes Halo run
  the outcome. Verified live: `outcome_id: 4` (`Resolved`) with `sendemail: false`
  moves the ticket to `Closed` and sets `dateclosed`.
- **Closure is now verified, not assumed.** After posting, the command re-reads
  each ticket and compares its `status_id` to the outcome's target status. A
  closure that did not land is reported as a failure (`action posted but ticket is
  still status 37; expected 9`), and the process exits non-zero. `closed`,
  `skipped` and `failed` are reported per run.
- **Already-closed tickets are skipped** rather than closed twice, so a re-run is
  safe.
- **Email is explicit**: closure is internal by default (`sendemail: false`,
  hidden from the user); `--notify-user` opts into the outcome emailing the end
  user.
- **Fixed the exit-code double render**: a failed close printed its report and
  then a bogus `{"error": "1"}` payload, because `_run` turns a `SystemExit` into
  its own error document. The command now decides the exit code after rendering.
- **Fixed the git probe's contract**: `find_winget_pr_via_git` returned `branch`
  while the caller reads `headRefName`, so the 1.20.0 dance discovered the winget
  PR in under a second and then crashed with `KeyError`. The probe now returns
  both keys, pinned by a test.
- Evidence: `tests/test_cli_close.py` (payload uses `outcome_id`, verification
  catches a no-op action, already-closed skip, explicit notify, id parsing) and
  `tests/test_release.py` (git discovery returns the caller's key). Live proof:
  24 tickets closed through outcome 4, each confirmed by readback with a
  `dateclosed` timestamp.

## 1.20.0 - 2026-10-26

- **`halocli tickets close` closes through a Halo action/outcome, never a bare
  status write.** Halo's own flows close a ticket by submitting an action whose
  outcome carries the new status (this tenant's `Resolved` -> `Closed`), which is
  what records the closure note, the agent and the audit trail; writing
  `status_id` skips all of it. The command takes one or more ticket ids, previews
  the exact `POST /Actions` payloads with zero network calls, and on apply
  re-reads `/Outcome` and `/Status` first to *prove* the outcome closes a ticket
  before sending anything - an outcome that sets no status, points at an unknown
  status, or lands somewhere other than a closed status is refused. Results are
  one row per ticket, and `status_source: outcome` records where the status came
  from.
- **Ticket writes that carry `status_id` now warn** in their preview, pointing at
  `halocli tickets close` so the direct-status shortcut is never taught silently.
  The write is still offered: the CLI steers, it does not forbid raw work.
- **Release pipeline hardening** (both defects proven on the 1.19.1 release):
  - `Notify mtg-winget` retries a rate-limited dispatch with backoff and, if the
    dispatch token's quota is exhausted, fails with wording that says so and
    tells the operator to rerun the job - instead of reporting a build failure for
    a quota problem.
  - `Upload MSI to release` accepts an already-attached asset when its SHA256
    matches, so `gh run rerun --failed` can finish a late-stage failure. It still
    refuses to replace a verified asset with different bytes.
- **Quota-free release probes**: `find_winget_pr` now discovers the releaser's
  branch and PR number from `git ls-remote` (branch prefix + `refs/pull/*/head`)
  before touching the API, and `release_has_msi` answers via a HEAD on the release
  download URL. GitHub's ref-shaped facts and asset bytes do not come out of the
  5,000/hour REST budget, so a release keeps its footing when that budget is gone.
- Evidence: `tests/test_cli_close.py` (offline preview, one action per ticket,
  refusal of non-closing/unknown/no-status outcomes, id parsing),
  `tests/test_cli_writes.py` (the status_id steer), `tests/test_release.py`
  (git-first discovery, URL-based MSI probe, API fallback retained).

## 1.19.1 - 2026-10-26

- **`halocli bulk` now refuses a plan that would fail on the wire**, before the
  preview prints and long before anything is sent. Two real failures from a
  production run are now caught up front with exact messages:
  - **Array-body shape**: Halo's collection writes take an array, and passing an
    object answers `400 Cannot deserialize the current JSON object ... into type
    'Actions[]'`. `schema.validate_request` returned *no opinion* for an object
    where the spec declares an array, so `bulk` previewed clean and died on its
    first call. That mismatch is now a validation problem (`body must be a JSON
    array for POST /Actions ...`), and it applies to `raw` too.
  - **Spec-blind mandatory fields**: the vendored spec declares no required
    properties anywhere, so a ticket without `category_1` previewed clean and was
    refused with `Category is mandatory`. `bulk` now applies a small, documented
    house-rule table (`HOUSE_REQUIRED_FIELDS`) keyed by method and collection
    path, each row naming the wire error it prevents.
- Validation moved **ahead of the preview** instead of running only on `--apply`:
  a plan that cannot complete should fail where nothing has been sent. Payload
  shape (`problems[]`, `category: validation`, exit 1) is unchanged, and
  `--no-validate` still bypasses both the spec check and the house rules.
- Evidence: `tests/test_bulk.py` (house rule, array shape, reads ignored, CLI
  refusal before preview) and `tests/test_schema.py` (object-where-array problem,
  array still accepted); the two affected fixtures now encode the real wire shape.

## 1.19.0 - 2026-10-22

- **Codemode sugar for the MCP server** (`halocli serve`), so scripts can fetch
  broadly and filter before the model sees anything:
  - `halo_batch` runs up to 25 **GET** operations in one call (default
    concurrency 5, cap 10), bounds each item at 6k chars and isolates failures
    per item. It is deliberately read-only: batching must never amplify the
    write guardrail.
  - `halo_sql` runs one guarded SELECT against the local offline mirror. It
    never reaches the tenant; a missing mirror fails with a hint to
    `halocli sync` instead of silently querying live data.
  - `serve --profile NAME` and `serve --db PATH` set process-wide defaults
    (a per-call `profile`/`db` argument still wins), removing the old
    single-profile accident where `serve` had no profile flag at all.
- **`halocli bulk`: the bounded JSONL bulk driver** (issue #73). A plan is one
  operation per line (`#` comments allowed); preview performs zero network
  calls; execution requires `--apply --yes`, runs sequentially, spec-validates
  writes unless `--no-validate`, and stops at the first failure unless
  `--continue-on-error`. `applied`/`failed`/`skipped` always sum to the plan
  size, so an early stop is explicit rather than implied.
- Evidence: `tests/test_mcp_server.py` (five-tool catalog, batch ordering and
  isolation, SQL guard/truncation/missing-mirror, serve defaults) and
  `tests/test_bulk.py` (strict parsing, offline preview, ordered apply, stop
  and continue semantics, CLI refusal paths). No tenant writes were added; the
  preview/apply contract is unchanged.

## 1.18.0 - 2026-10-14

- **Release harness: resumable, bounded and safe to re-run** (`scripts/release.py`,
  consolidating PRs #115/#117, issue #65):
  - the whole dance logs timestamped progress, and every wait is bounded by a
    wall clock — `wait_pr_checks` polls with a timeout instead of hanging on
    `gh pr checks --watch` forever.
  - the MSI stage is now idempotent: it reuses a version-matched active run,
    skips dispatch when the release already carries `halocli.msi`, and **aborts**
    on multiple active runs or on active runs whose version identity is unknown.
    A re-run after a partial failure can no longer double-dispatch or silently
    attach the wrong build.
  - a lost `gh workflow run` response is reconciled by observing the workflow
    runs rather than blindly retrying (which could double-fire the build).
  - `.github/workflows/release-msi.yml`: the workflow run name carries the
    target version, and the MSI upload drops `--clobber` so an overlapping build
    cannot replace the asset the release script already verified.
  - `tests/test_release.py`: 25 tests pin the resume, reconcile and
    dispatch-uncertainty branches; `RELEASE.md` documents the resumable flow.

## 1.17.0 - 2026-10-14

- **Bifrost → Halo converter** (`scripts/bifrost_convert.py` over the new
  importable `src/halocli/bifrost_convert.py`): Bifrost integration YAML →
  `POST /CustomIntegration` bodies, method YAML → `POST /CustomIntegrationMethod`
  cascades, and Bifrost workflow functions → **executable** `/Webhook {type:1}`
  runbook graphs (steps + action edges, plus a `_phase_bindings` sidecar).
  Offline by default (writes `halo_out/` JSON, no network); `--apply --profile`
  fires on a tenant, trial-only. Every converted primitive was fire-proven on
  both branch edges rather than assumed, and the converter grew v2 → v23
  against live evidence:
  - v3–v9: branch translation + the `approval_result` rule, else-branches and
    native event triggers, comparison guards decoded from Halo's own criteria
    operator table, the ticket-writer primitive (`aa8`/`aat3`), runbook
    chaining (`aa24`), ticket-field guards, and the subscriber-filter port
    (`--trigger-filter`);
  - v10–v17: helper inlining + constant folding + unreachable pruning (a real
    voicemail workflow ran to completion), multi-runbook orchestration in one
    apply, variable-vs-variable comparisons **proven non-transferable** by a
    control-leg probe, membership guards (`in`/`not in`), int/float/bool
    truthiness, ticket create/update joining the note writer, dynamic `aa8`
    bodies (`<<input>>` interpolation), and `try/except` → failure-edge
    routing;
  - v18–v23: the voicemail capstone (three workflows, one apply, every run
    `status2`), the message-template catalog, AI/SQL actions
    (`aa18`/`aa25`/`aa26`) with Halo's own templates as a regression oracle,
    the Huntress integration (102/102 catalog methods created and read back),
    and the await-result / `try`-else mapping gaps.
- **Spec-generated method catalogs** (`scripts/openapi_methods.py`): a vendor
  OpenAPI spec renders straight into the converter's `--methods` pipeline,
  proven live end-to-end (run 2780 `status2`, recovery edge exercised).
- **Huntress integration builder** (`scripts/build_huntress_integration.py`):
  a persistent (not self-cleaning) integration — refuses production hosts and
  double-create, `--cleanup` removes it explicitly; evidence in
  `huntress_integration_evidence.json`.
- **Teams end-user chatbot configuration** (`scripts/teams_chatbot_config.py`,
  usehalo guide 1080): read mode snapshots `GET /Control/Teams`, the three
  Control chatbot fields and every `ChatProfile` (secrets presence-only);
  `--apply` does a per-field read-modify-write of `POST /Control` with readback,
  drift detection and restore-on-drift. Trial-only by default — production
  requires the explicit, logged `--allow-production` override, and host-aware
  output paths keep trial evidence separate (`..._prod.json`).
- **Teams manifest packaging**: the same tool now generates the `color.png` /
  `outline.png` icons Teams requires (stdlib PNG, from the data-URI format the
  UI sends) — Teams rejects icon-less packages, which is what blocked the first
  production upload.
- **Control census** (`scripts/control_census.py`): the `/Control` singleton
  (4371 properties) gets a durable family map (offline, vendored spec: teams 54,
  chat 55, notification 19, Azure/entra 117) plus an empirical `--probe`
  writability sweep (trial-only) that records which fields Halo silently refuses
  and which it normalizes or re-encrypts server-side.
- **Registry enrichment** (`spec/halo_overlay.json`): `/ClientCache`, `/Workflow`
  (create/update + delete), `/CustomIntegration` (CRUD) and
  `/CustomIntegrationMethod` carry curated descriptions now, each promoted from
  raw on a live create-verify-delete round-trip.
- **Security**: duplicate-page recovery is bounded by the caller's
  `max_records`/`max_pages` budget — it can no longer issue unbounded
  `count=<total>` downloads, and `--all` stays the only unbounded opt-in
  (finding 478). The SSRF/S5144 stragglers in `client.py` are closed with inline
  origin/scheme/userinfo guards at the exact sinks (helper-based guards never
  counted), and the token POST is pinned to the auth origin. The Sonar backlog
  was cleared across three batches: all 14 vulnerabilities, all 3 bugs, the 82
  composite test assertions split (S9073), and the mechanical smell sweep.
- **README**: restructured into Install / Configure / Examples / Resource
  Commands / Endpoint Coverage / Bifrost Compatibility / MCP Server sections;
  added Halo's documented rate limit (700 req / 5 min, 429 + Fair Use Policy),
  release-ladder tracking, and per-instance version snapshots.
- Tests grew alongside every item above (converter fixtures, the census probe
  loop and `run()` paths, the Teams fake-client paths, and the paging-recovery
  ceiling regression) — all local, no tenant contact in CI.

## 1.16.0 - 2026-10-03

- **/Feed is now walked properly (cursor paging).** `/Feed` has no page
  numbers: the pageinate trio is ignored (page 2 = page 1 verbatim,
  `page_size` discarded), while the spec documents `count` +
  `older_than_id`/`newer_than_id`. `HaloResource.cursor_paging` marks the
  stream and `list_all` walks `count` windows via the cursor instead of
  looping pages:
  - proven live before building (mirror_evidence.json ->
    `feed_cursor_proof`): `count` sets the window (500 honored, no small
    cap), `older_than_id` returns a strictly-older **disjoint** window
    (boundary exclusive), `newer_than_id` is empty at the top (correct),
    and the paging trio stays ignored alongside `count`;
  - four independent termination guards (short window, non-advancing
    cursor, repeated-id stall, caller ceilings) plus id dedup — the
    non-terminating client-cursor walk Servosity avoided
    (msp-skills #264/#273) cannot occur here, and their "100 fetched /
    62 stored" overlap symptom is structurally impossible;
  - `feeds list --max-records 25` live: 25 rows, strictly-descending
    unique ids across 3 windows, honest truncation ("25 of 166,187"),
    no `paging_ignored`; `--all` now genuinely streams the whole feed;
  - `sync --all-resources` rides the same path: feeds mirrors bounded
    windows instead of tripping the page-repeat recovery with
    `count=166187`.
- Other clients surveyed for this issue: Servosity's Go CLI takes a
  single `count` window per sync and refuses to walk; Mendy Green's
  pyhaloapi has no pagination at all (one GET per call); the answer was
  in Halo's own OpenAPI spec the whole time.
- Tests: full-walk coverage with cursor values, ceiling truncation,
  stall no-duplicates, drain, unusable ids, `feeds list` end-to-end,
  sync cursor walk bounded at the default ceiling.

## 1.15.0 - 2026-10-03

- **Offline mirror + local digests** (`sync` / `sql` / `standup` / `triage`):
  - `halocli sync` mirrors registry resources into local SQLite:
    JSON-first rows (duplicate ids preserved via sequence), per-resource
    views (`SELECT summary FROM tickets` works), sync-time label
    hydration (agent/status/client names baked into the JSON), bounded
    at 500 rows/resource (`--all` opts out), truncation recorded in
    `mirror_state` and surfaced by the digests, and per-resource
    failures recorded without wiping prior rows. Default = the
    14-resource ops core; `--all-resources` covers the registry.
    Tickets sync newest-first (proven: `order=dateoccurred` with the
    literal `orderdesc=true` — `1` sorts ascending).
  - `halocli sql` — SELECT-only against the local file (single
    statement, conservative keyword guard, `--limit` reported not
    implied). Never reaches Halo.
  - `halocli triage` — open tickets oldest-first with resolved names,
    stale thresholds and per-agent/status counts; `--closed-status`
    configurable because status ids are tenant-specific (proven: our
    tenant has no status 8 — hardcoded id sets are not portable).
  - `halocli standup` — per-agent closed-in-window (via `dateclosed`),
    open now, oldest open, top client.
  - Evidence (`mirror_evidence.json`, `scripts/mirror_evidence_probes.py`,
    GET-only): `datecreated` is always null (use `dateoccurred`),
    ticket payloads carry no `agent_name`, `hasbeenclosed` correlates
    exactly with status Closed, `/Feed` page 2 is page 1 verbatim and
    ignores `page_size`, `/Actions` unfiltered times out even at 20s.
  - Concepts adapted from Servosity msp-skills (Apache-2.0): the
    SELECT-only guard stance and hand-written digests; every field note
    re-proven on our tenant before shipping.
- `scripts/release.py`: winget PR wait raised 900s -> 3600s (the v1.14.0
  release proved the bot's webhook can lag past 15 minutes).
- Tests: sync ceiling regression, duplicate-id preservation,
  failure-keeps-rows, repeated-page dedup, guard allow/refuse matrices,
  and sql/digest fixtures — all local, no tenant contact.

## 1.14.0 - 2026-10-03

- **The todo surface, finished** (from a real operator struggle — issue
  context below):
  - **`halocli todo list` / `get` / `complete`** — none existed before
    (only add/import-ms/web). `list` now filters SERVER-side with the
    documented `tasksonly` + `hidecompleted` + `agents` params (proven
    live:331 tasks tenant-wide,331→308 with hidecompleted,331→324 for
    agent37) and pages properly — the old client-side filter read only
    the first200 appointments, hiding tasks beyond that window, and its
    `agent_id` param was silently ignored (Halo wants `agents`).
    A repeated page stops the loop (the issue #24 lesson).
  - **Completion semantics confirmed live**: `complete_status` is
    **0 = done, -1 = open** (331 tasks:5 done /326 open; no
    complete_date anywhere) — `complete` previews the exact payload
    (including `complete_status: 0`) and fires only with
    `--apply --yes`.
  - **`todo add` now previews first** — it used to fire unconditionally,
    contradicting the README's preview-first contract for writes.
  - The empty `to-dos` resource now points at `halocli todo list`.
- **Profile defaulting**: with exactly one configured profile, `default`
  resolves to it (values AND the token-cache key via the profile's
  resolved `profile_name`) — no more `--profile thomas` on every
  command. Multiple profiles → the error lists the configured names.
  Explicit missing names still fail.
- **Unknown `--param` warnings**: Halo silently ignores undocumented
  query params (`--param assigned_to=37` returns all137,672 tickets);
  `list` now warns per param against the spec with close-match
  suggestions at a conservative0.72 cutoff (clinet_id → client_id;
  assigned_to → no misleading guess). Documented params pass silently
  (agent_id proven filtering:137,672 →731).
- Tests: server-filter/paging/dedup/done cases, complete/add preview +
  apply gates, profile fallback + name resolution, param warnings.
  Full suite559 green (ruff, mypy, ledger clean).



## 1.13.0 - 2026-10-03

- **Label hydration: no more mapping tables.** Halo returns bare foreign
  keys on detail and most list rows (`status_id: 9`, `agent_id: 1`);
  `list`, `get` and post-`apply` results now resolve them to the tenant's
  own labels beside the raw id — `status_name: "Closed"`,
  `tickettype_name: "Quick Time"` — so operators never need to know what
  "status 9" means:
  - **37 curated resolvers** (status, priority, agent, ticket type,
    client, site, team, SLA, user, asset, outcome -> buttonname,
    categoryid_1..4 -> category_1..4, …), every one test-bound to an
    existing resource and an evidenced label column (table_fields or spec
    POST properties)
  - bounded cost: one list fetch per lookup entity per command run,
    capped per-id detail fallback (budget100) for ids past page one;
    failed ids are tolerated; `--no-labels` opts out entirely
  - never overwrites a label Halo sent (including its seeded empty
    strings where the FK is unset); raw ids untouched; JSON gains a
    `labels_added` count only when hydration fired
  - table output prefers `<stem>_name` over `<stem>_id` when the label
    is present (presentation only — JSON keeps every key)
  - Halo quirk nailed down: `/Priority` rows are GUID-keyed with an
    integer `priorityid` column while tickets store the integer
    (`/Priority/4` -> 404) — the resolver joins on `priorityid` and
    never fires the doomed detail probe
  - write previews remain zero-network (ids are the correct wire
    format); live-verified on ticket 162483: all six core FKs labelled
- **15 new tests** (`tests/test_labels.py`): resolver validity, no-
  overwrite, detail fallback + budget cap, failure tolerance, disabled
  mode, placeholder/exotic ids, category pairs, table-column
  substitution, and CLI-level hydration/`--no-labels` wiring.
- 531 tests pass, ruff clean. Version1.13.0

## 1.12.0 - 2026-10-02

- **Tackle-the-25: every deferred decision resolved** (user directive:
  "tackle the25"). Each op moved to a final, evidence-cited disposition:
  - **Promoted CUD (8 ops)**: address (site_id+line1 - the schema's
    structural anchor), contact-groups (name), contact-group-contacts
    (ccgid+cuid link pair, itemsupplier precedent) and
    contract-schedule-plans (contract_id+subject - planning fields, no
    money or automation flags). Write-enabled60 -> **64**.
  - **Promoted ops (2)**: `contracts next-ref` (computes the next
    reference from a contract-shaped body) and `users prefs`
    (lang/theme/userdetails - benign preferences on a live-proven
    family).
  - **Argued raw, finally (15)** - deferral notes replaced with
    schema-cited reasons: client-contract core (autotopup billing fields
    + outbound invite/email flags), contract approval (signature/token),
    contract rules (execute against contracts), contract schedules
    (amount field), SupplierContract x3 (403 scope + costing),
    appointment Booking (invites) and Generate (EMPTY body),
    Attachment base (spec declares no request body - the upload family
    owns it), report deletion (clone-op overlap + published consumers).
  - The10 promoted ops' defer overrides were removed (registry mapping
    now speaks for them).
- Ledger: first-class496 -> **506**, backlog33 -> **8** (only the four
  auth-gated routes and the four no-list-route probes remain),
  deliberately-raw893 -> **908**.
- Contracts README paragraph rewritten to record the resolution;20
  overlay prose actions for the newly surfaced routes; new
  TACKLE25_CUD evidence test binds required fields to the spec POST
  schemas. Version1.12.0

## 1.11.0 - 2026-10-02

- **Spec currency proven**: upstream swagger diffed against the vendored
  build - operation-for-operation identical (1,455 ops, zero adds/removes,
  operationIds intact). The checker is committed as
  `scripts/check_spec_currency.py` (exit1 on drift with re-vendor
  instructions); today's verdict: **NO DRIFT**.
- **incoming-emails promoted** (first-class494 -> **496**): the last
  ReadTimeout hold is resolved - a120s-budget probe answered200 with
  envelope `emails` and **22,440 rows**. The quirk is now evidence, not
  mystery: count/page params are ignored (one bare dump), which is exactly
  why the15s sweep budget timed out15/15; the default500 ceiling still
  bounds CLI output and reports truncated. Writes stay deliberately-raw
  (mail stance). Registry180 -> **181**.
- **Real-id detail probes for the three no-list-route holds** (evidence
  into probe_results.json + policy reasons): FaultsForecasting/162483 ->
 404, CustomTableCSV/1 ->400 {} (route alive, bare request incomplete),
  DatabaseLookupConfirmation/2 ->404 - all stay backlog because the
  segments have no list route, but the notes now carry real-id evidence
  instead of "probe".
- Ledger: first-class494 -> **496**, backlog35 -> **33** (sum1455)

## 1.10.0 - 2026-10-02

- **Every remaining covered backlog op is now argued** - the generic
  "promote it or argue it" note is gone from the ledger (Phase-0's
  deliberately-raw obligation discharged with per-group, user-accepted
  reasons):
  - money/mail/security/audit/automation/SQL/executable-code/per-agent-UI/
    operational-live-state/undocumented surfaces -> **deliberately-raw**
    with the standing arguments recorded in coverage_policy.json
    (op_overrides), e.g. money stays raw because first-class sugar would
    normalize financial mutations; SQL stays raw because command sugar
    would normalize arbitrary execution
  - pending-decision holds stay **backlog with specific reasons** (no
    longer generic): contacts (user deferral), contracts (contracts
    decision), appointment nested routes (recipe-driven family),
    generic attachment POST/DELETE (multipart semantics), Users/prefs
    (payload undetermined), report deletion (clone op covers creation)
- **Writes-batch-3:8 full-CUD promotions** (write-enabled 49 ->60 total):
  crm-note-replies, certificates, email-template-variables,
  release-note-groups, release-pipelines, ticket-type-groups,
  item-suppliers, product-components - required fields are commented house
  choices bound to the spec POST schema's own properties (the spec
  declares required: [] everywhere)
- **POST-only tier: the write contract is amended** - delete is offered
  iff the spec offers DELETE /{id}: agent-check-ins, call-log and to-dos
  join as create/update-only commands (no delete command, asserted)
- **8 nested action ops**: agents clear-cache, email-templates preview,
  kb view + vote, lookups clear-cache, reports bookmark + create-pdf +
  print (all spec-verified, never fired)
- 50 overlay prose actions for the newly surfaced write/action routes
  (two passes - a membership bug skipped the7 DELETE pairs first; caught
  by the prose audit before CI)
- Ledger: first-class 467 -> **494**,
  backlog 237 -> **35** (all remaining have specific
  reasons), deliberately-raw 718 -> **893**
- Registry stays180; write-enabled49 -> **60**; version1.10.0

## 1.9.0 - 2026-10-02

- **Route-verified read campaign: every backlog GET probed, the reachable
  ones promoted** (the "mapped out, quirks understood" pass):
  - **54 new resources**: 52 collections probed live 2026-10-02 across up to
    15 parameter attempts each (documented spec params, known tenant scope
    ids, truly bare, count=100) - every route answers **200 but the tenant
    holds no rows**, and the vendored spec ships no response schemas, so
    `table_fields` stays **id-only** until a populated tenant yields column
    evidence (a test forbids inventing columns); `list_key` binds to the
    sweep envelope, `supports_get` to the by-id probe verdict - plus the 2
    row-evidenced winners **asset-changes** (changehistory envelope, rows
    need `asset_id`) and **asset-software** (rows need `device_id`)
  - **8 nested GET ops**: agents me, sites stock-bins, assets
    all-software-versions + next-tag, teams tree, timesheet-events
    forecasting (all live with row counts), downtimes downtime-calendar and
    report-repositories report-categories (live, empty)
  - quirks recorded instead of glossed: /incomingemail is a persistent
    ReadTimeout (15 attempts at 15s); /Client/me and /ReportData/{id} answer
    401 (client-credentials can't prove the route); /Timesheet/mine 403;
    /Mailbox/{id}/OutlookContacts 400 ErrorAccessDenied with a real
    mailbox id - all four pinned via policy op_overrides with reasons
  - the schema shortcut was tested and REJECTED: 60/62 sampled responses
    carry no schema in the vendored spec (and the one that resolves is the
    paged envelope, not row props) - columns stay evidence-only
  - evidence files committed: `probe_results.json` + two GET-only runners
    (`scripts/get_backlog_probes*.py`, structurally write-free)
  - Registry 126 -> **180**; policy:54 segments -> covered; README list
    regenerated; three evidence tests added
  - Ledger: **first-class 364 -> 467**,
    backlog 340 -> 237

## 1.8.0 - 2026-10-02

- **Issue #24 fixed: list can no longer duplicate rows when Halo ignores
  paging** — the generic loop now detects a page identical to the previous
  one, never appends it, and makes one bounded recovery with
  `count=<record_count>` (the documented workaround, automated). The payload
  reports `paging_ignored: true`; if count is ignored too, page 1 stands
  with honest truncation. An empty page while Halo's total is unmet is now
  reported as truncated instead of reading complete. Live-verified on
  `/CRMNote?toplevel_id=1`: 150 items/50 distinct → **133 items/133
  distinct**. Four unit tests + two CLI-level tests pin the behaviour;
  the crm-notes registry comment now documents the fix, not the workaround.
- **Writes-batch-2: 12 config/reference resources gain first-class
  create/update/delete** (write-enabled resources 37 → **49**), chosen from
  production sweep row evidence:
  - identity/org config: organisations (tenant profile), teams, suppliers;
    scheduling: slas, workdays, holidays; catalogue: products; the
    custom-field family: fields, field-groups, field-infos, custom-tables;
    lookup values: lookups
  - every route spec-verified (`POST` + `DELETE /{id}`;
    `find_write_mismatches` empty), never fired at a tenant
    (`verification: spec`); required create field = observed primary column
    (asserted by `test_write_batch2_required_fields_are_observed_columns`)
  - **held back with evidence, not habit**: billing-templates turned out to
    be prepay auto-topup money automation (row keys), Currency/Tax carry
    rates and accounting integrations, Item carries baseprice/costprice,
    Projects/Opportunities/Journey carry cost/mileage, Template schedules
    ticket creation, DatabaseLookup runs sql_script, Feedback would
    fabricate/remove CSAT records, TopLevel's purpose stays ambiguous —
    plus the standing money/mail/security/UI holds
  - 48 overlay prose actions; two found upstream prose already present
    (DELETE /Field/{id}) and were dropped so fill-if-missing never
    overwrites upstream text
  - **455 tests**, ruff clean, ledger fresh
  - Ledger: **first-class 340 → 364**, backlog 364 → 340

## 1.7.0 - 2026-10-02

- **Writes-batch-1: 23 config/reference resources gain first-class
  create/update/delete** — the first write promotion of Phase 2 and the
  largest backlog reducer so far:
  - asset/inventory config: asset-groups, asset-types, item-groups,
    item-stocks, stock-bins; ticket config: tags, outcomes, categories,
    ticket-types, ticket-areas; commercial config: releases,
    release-types, email-templates, faq-lists, cost-centres,
    budget-types, cabs, call-scripts, qualifications,
    service-categories, services, pdf-templates, to-do-groups
  - every route spec-verified (`POST` on the collection, `DELETE /{id}`;
    `find_write_mismatches` empty) and **never fired at a tenant**
    (`verification: spec`); preview-first semantics unchanged
    (`--apply --yes` gates execution)
  - one required create field per entity = the observed primary column
    (from live sweep `table_fields`, asserted by the new
    `test_write_batch1_required_fields_are_observed_columns`) — the spec
    declares no required fields anywhere, so the choice is a commented
    house assumption per the `agents` precedent
  - **92 overlay prose actions** (46 write routes lacked
    summary/description upstream), baked into the built spec with the
    vendor's fill-if-missing `apply_overlay`
  - deliberately held back: money records (invoices, quotations,
    purchase/sales orders, prepays), mail senders (outgoing, mailboxes),
    security (roles, user-roles), workflows/triggers/alerting, and
    POST-only entities (call-log, schedules, expenses, timesheets — the
    spec has no `DELETE /{id}` route for them)
  - Ledger: **first-class 294 → 340**, backlog 410 → 364 (+46 write
    ops); write-enabled resources 14 → **37**

## 1.6.0 - 2026-10-02

- **Phase 2 batch 2: 78 sweep-evidenced resources promoted in one pass** —
  the largest single promotion, generated from production sweep evidence
  (`sweep_results.json`) and gated by the evidence-bound test:
  - reads-first: `list`/`get` on every segment whose sweep collection GET
    answered 200 with real rows; POST/DELETE deliberately stay `backlog`
  - `table_fields` = columns observed on live rows (uncapped re-probe for
    `asset-types` where the sweep's 30-key cap hid `name`), `list_key` =
    observed envelope, `supports_get` = what the id-route probe answered
    — all asserted by `test_sweep_promoted_columns_come_from_sweep_evidence`
    (now covering **88** promoted resources)
  - mail/ticket/billing/scheduling/inventory/config surface: outgoing,
    email-templates, tags, lookups, outcomes, call-log, mailboxes,
    charge-rates, purchase-orders, sales-orders, stock-*, view-*,
    workflow-*, event*, notification*, organisation, holidays, products,
    services, roles, … (full list in README)
  - **76 overlay prose actions** (38 surfaced GET pairs had no
    summary/description upstream) — one generator bug caught by the
    enrichment gate mid-flight (uppercase method in targets), fixed
  - quirks honored: `Holiday/{id}` detail crashes on probe-ids (collection
    healthy — promoted with the quirk documented, flip-pin updated);
    `ServiceRequestDetails` genuinely has no display-class column
  - Ledger: **first-class 149 → 294**, backlog 554 → 410; registry
    48 → **126**; README list regenerated from the registry (authoritative
    order); `pdf` search ranking now surfaces `pdf-templates` (resource
    names outrank operations — pinned in the MCP test)

## 1.5.0 - 2026-10-02

- **Phase 2 batch 1: ten backlog resources promoted, reads-first**, every
  column bound to production sweep evidence (`sweep_results.json` — a test
  asserts each `table_fields` entry (bar the universal `id`) was observed
  on a live row, `list_key` matches the observed envelope, and
  `supports_get` matches what the id-route probe answered):
  - **mail ops:** `outgoing` (envelope `outgoing`, 702 rows — outbound mail
    queue), `outgoing-attempts` (`attempts`, 7,047 delivery attempts —
    mail-flow troubleshooting), `email-templates` (94)
  - **ticket/CRM config:** `tags` (103; also gained the missing `GET /Tags`
    prose via overlay), `popup-notes` (164; no `/{id}` route in spec →
    `supports_get=False`), `lookups` (1,122), `outcomes` (91 — TOutcome
    ticket-action outcomes)
  - **comm/billing:** `call-log` (`calllog` envelope), `mailboxes`,
    `charge-rates` (billing config, writes stay backlog)
  - Ledger: **first-class 130 → 149**, backlog 573 → 554 (their POST/DELETE
    correctly remain backlog); policy marks the ten segments `covered`
    (the generator's registry-consistency gate demanded it — working as
    designed).

## 1.4.1 - 2026-10-02

- **Phase 1 complete: the production GET sweep** — all **797** GET
  operations probed read-only against midtowntg (`sweep_results.json`,
  structurally write-free runner: GET-only code path, probe-token path
  params that touch no records, action-verb path segments skipped,
  batches with pauses, resumable).
  - Verdicts: **358 live-200** (envelope + row-key evidence per endpoint;
    239 bare-array envelopes), 292 route-verified via validation-404/400,
    110 param-required, plus **401 ×4, 403 ×5, 404 ×6, 500 ×13, timeouts ×5,
    302 ×4** — every one recorded with path + disposition.
  - **149 backlog GETs are now live-200** — promotion-ready with real
    envelope/field evidence instead of spec guesses.
  - The sweep **confirmed existing declarations** rather than contradicting
    them (`salesmailbox` was already `live:500`, `list-images` `live:404`).
  - **7 disposition flips to `dormant`** with live evidence folded in via a
    new per-operation `op_overrides` policy layer (dead routes `/Users/me`,
    `/Users/onbehalf`, `/Appointment/Booking`; broken sub-routes
    `DashboardLinks/FilterValues`, `Feedback/FeedbackMessage`,
    `TaskMonitorEvent`, `Holiday/{id}`), plus enriched reasons for
    `/Timesheet/mine` (live403) and `/Client/me` (live401).
  - Ledger `_meta.sweep` references the results file, keeping freshness
    coupled to sweep re-runs; regression test pins every flip.
- Docstrings for the sweep runner (CodeRabbit coverage gate).

## 1.4.0 - 2026-10-02

- **Coverage ledger: every spec operation, explicitly classified** — the
  enforcement spine of the endpoint-promotion effort.
  - `coverage_ledger.json`: all **1,455** spec operations with a disposition —
    `first-class` (130, registry-derived command mapping), `backlog` (579,
    candidate/probe rationale in `note`), `deliberately-raw` (719, argued
    reasons), `dormant` (4, live evidence), `junk` (23).
  - `coverage_policy.json`: segment-level human classification (374 segments;
    spec-reading scout pass, mechanically validated) plus per-endpoint live
    overrides (Addressbook's tenant 500).
  - `scripts/build_coverage_ledger.py [--check]` + 4 tests + a CI gate in the
    Coverage Oracle job: a stale ledger **or any unclassified segment**
    (e.g. from a spec re-vendor) fails CI until a human decides.
  - First application already paid off: the ledger surfaced **75 hidden
    operations inside registry-covered segments** (the deferred money writes
    incl. `POST /RecurringInvoice/process`, the pending contracts writes,
    `GET /Timesheet/mine`/`POST /Timesheet`, `/Agent/me`, kb `View`/`vote`…)
    — a precise, evidence-carrying promotion backlog.

## 1.3.1 - 2026-10-01

- **Declarations now describe the proven Quick Time workflow** (both learned
  from the live booking session + the workspace's production recipe,
  `bifrost-workspace shared/halopsa/tools/timeentry.py`):
  - `appointments`: `write_preview_fields` extended to the full
    completion recipe (`complete_status/date/timetaken/notehtml/agent_id`,
    `chargerate`, `utcoffset`, `apfaultidremoved`, `agents`, `note_html`,
    `followup_*` mirrors…) — completing an existing appointment marks it
    done on dispatch **and** logs actual time (which may differ from the
    scheduled window). Previously all 28 of those fields fired
    pass-through warnings on every completion preview.
  - `timesheet-events`: corrected against live probes — the API view
    exposes `id: 0` on every row (the old "ids come from the POST
    response" claim was wrong), minimal creates die as
    515/`Record not found`, and the create contract now mirrors the
    workspace-proven **QuickTime recipe** (`subject` + `start_date` +
    `end_date` required; Halo derives duration — their production payload
    sends no `timetaken`, so the old `(subject, timetaken)` set would have
    blocked it). `note`/`event_type`/`lognewticket`/`charge_rate`/`agents`/
    `break_*` joined the preview shape (the `note` warning that prompted
    this is gone).

## 1.3.0 - 2026-10-01

- **New `timesheet-events` resource** (promoted from `raw`, slice ⑦): `list`/
  `get`/`create`/`update`/`delete` plus a `mine` operation (`GET
  /TimesheetEvent/mine`, `live:403` on this tenant). The declaration carries
  every measured quirk: the response is a **bare array whose count/page
  params are ignored** (full dump per call — bound it with `--param
  agent_id=N` or ISO `start_date`/`end_date`; date-only values mis-filter,
  #24), and **every list row carries `id: 0`**, so ids must come from the
  POST response rather than list output. `required_create_fields` =
  `subject` + `timetaken`, mirroring `todo.py`'s proven-working time-log
  payload (spec declares none). Registry: 38; write resources: 14; six
  overlay actions fill POST/DELETE/mine prose.

## 1.2.0 - 2026-10-01

- **New `canned-text` resource** (promoted from `raw`, slice ⑥): `list`/`get`
  plus first-class `create`/`update`/`delete` (preview-first) and a
  `favourite` operation (`POST /CannedText/favourite`). Live reads
  2026-10-01: bare-array list (5 rows — `list_key` deliberately None),
  detail 200 with `text`/`html`/`_canupdate`. `required_create_fields` =
  `name` + `text` (spec declares none; live rows always carry both).
  Registry: 37; write resources: 13. Six overlay actions fill the missing
  POST/DELETE/favourite prose.

## 1.1.1 - 2026-10-01

- **Fixed: malformed `--data` crashed with a raw traceback** on resource
  `create`/`update` and on `raw` — those paths called the unguarded JSON
  parser directly, so a typo'd inline body (or a bad file path) surfaced an
  uncaught `JSONDecodeError` on stderr. All `--data` paths now share the
  guarded loader: a structured `{"category": "validation", "error":
  "Invalid --data: …"}` on stderr and exit 1. Found live on the installed
  1.1.0 while verifying the `users update` MFA command; regression test
  covers all three commands.

## 1.1.0 - 2026-10-01

- **`users` becomes write-capable** — promoted from `raw` after a live
  end-to-end MFA chain (issue #28, test user 4266 under client 625,
  authorized): `halocli users create/update/delete` with zero-network preview
  and the `--apply --yes` gate.
  - **End-user MFA reset, first-class:**
    `halocli users update <id> --data '{"_revoke_authenticatorapp": true}'
    --apply --yes` — verified live: returns 200 even for unenrolled users
    (write-only flag, not echoed). Also exposed: `resetpassword`,
    `new_password` (tenant policy: >=16 chars, <=2 identical in a row,
    lower+upper+number+special), `locked`.
  - `required_create_fields` = the **live-proven set** (firstname, surname,
    name, emailaddress, client_id, site_id) — Halo's sequential 400s named
    `name` ("Username must be entered") and `site_id` ("A Site must be
    selected") explicitly; the spec itself declares zero required fields.
  - Findings from the chain: there is **no admin-side MFA enable**
    (`twofactor_enabled`/`authenticatorapp_configured` silently ignored, no
    POST embeds `Uname`, portal is Entra SSO-fronted) and MFA state is not
    readable on this scope (`authenticatorapp_configured` never returned,
    0/9 users). Full evidence in issue #28.
- **Fixed: `raw` treated array-body spec warnings as fatal.** Validator
  warnings inside array bodies arrive path-prefixed
  (`body[0]: warning: ...`), which missed the `startswith("warning: ")`
  split, so unknown properties were refused instead of surfacing as
  `spec_warnings` (the documented behavior). Classification now strips the
  validator's own `body[N]: ` prefix before the check
  (`_split_spec_problems`), with unit + regression tests — including
  CodeRabbit's follow-up: path text containing `warning: ` can no longer
  downgrade an unknown-endpoint refusal.
- **Review fixes from CodeRabbit (PR #29):** credential values
  (`new_password` et al.) are masked as `***` in all rendered write
  payloads — preview and post-apply — while the wire request is untouched;
  README examples use `<id>` placeholders instead of the real test-user id;
  docstrings added to touched test helpers and `raw`.

## 1.0.0 - 2026-10-01

- **BREAKING: `halocli search` renamed to `halocli catalog`** (offline
  registry + vendored-spec discovery), per the versioning policy — majors are
  reserved for breaking CLI behavior. `search` now means **live tenant
  search**. A legacy multi-term invocation fails with the migration hint
  ("offline catalog discovery moved to `halocli catalog`") instead of
  silently querying the tenant; single-term legacy calls resolve to live
  search, which is why this is a major, not a minor.
- **New `halocli search <term>`**: shaped cross-entity search over
  `GET /Search` (tickets, articles, clients, users, assets, services —
  grouped by the stable `use` key, since `table` is absent on service rows).
  Flags: `--count-per-entity` (1–100, server default ~5), `--limit` (output
  rows; Halo still returns everything — observed ~160 KB at 50/entity).
  Output carries `row_count`, `count`, `entity_counts`, `items[:limit]` and
  a `hint`; non-array bodies fail as `validation`, permission failures exit 1
  with a diagnostic. Verified live 2026-10-01 across 8 read-only probes.
- **New `searches` resource** (`/Search`) for registry coverage — reads are
  GET-only in the spec; `supports_get` is false because `/Search/{id}` does
  not exist. Registry total: 36.

## 0.14.0 - 2026-10-01

- **Three billing resources join the registry, read-only by design** (slice ④):
  `invoice-payments` (`/InvoicePayment`), `invoice-statuses`
  (`/InvoiceStatus`) and `recurring-invoices` (`/RecurringInvoice`) — each
  with `list`/`get`, live-verified envelopes and table columns taken from real
  list rows (payments: `client_name`/`amount`/`date`; statuses: `status_name`
  under the unusual `data` envelope; recurring: `total`/`nextcreationdate`,
  negative ids observed on this tenant).
  - **Deliberately no write metadata**: recording payments and the
    `POST /RecurringInvoice/process` bulk-invoice generator are the
    highest-stakes writes in the endpoint recon — they stay `raw` until
    read-back verification handlers exist. `invoice-statuses` config writes
    can join the preview-first surface later.
  - `/InvoiceStatus` was missing summary/description upstream — filled from
    `halo_overlay.json` (4 actions), applied offline (no refetch).

## 0.13.0 - 2026-10-01

- **`crm-notes` becomes write-capable** (promoted from `raw`): `halocli crm-notes
  create`, `update` and `delete` now exist with zero-network preview and the
  usual `--apply --yes` gate. `required_create_fields=("note",)` only — the
  spec declares no required fields and the anchor is polymorphic (client,
  supplier, quote, invoice, ticket), so demanding `client_id` would wrongly
  block supplier/quote notes. Verification `spec`: writes never fired at the
  tenant.
  - Live evidence 2026-09-30: envelope `{"actions": [...]}`, `GET
    /CRMNote/14630` → 200; `list_key="actions"` declared explicitly; table
    columns corrected (`datetime`, not the dead `date`).
  - Known read quirk documented in the declaration: Halo ignores `page_no`
    on `/CRMNote`, so `list` can duplicate rows when the result exceeds one
    page (`--param count=<n>` fetches in one page). Tracked as its own issue.

## 0.12.0 - 2026-10-01

- **`kb` becomes write-capable** (promoted from `raw`): `halocli kb create`,
  `update` and `delete` now exist with zero-network preview and the usual
  `--apply --yes` gate. Verified live 2026-09-30: list envelope is
  `{"articles": [...]}` with real pagination and `GET /KBArticle/{id}` returns
  200; the spec declares no required fields, so `name` + `description` are a
  documented assumption (per the `agents` precedent). `POST`/`DELETE` were
  never fired at the tenant — writes stay `verification: spec`.
  - Table columns corrected: live rows carry `name`, never the old `title`.
  - `list_key` declared as `articles` (previously found only by fallback).
- **`quotations` gains three write-gated operations** (promoted from `raw`):
  `lines`, `approval` and `view` (`POST /Quotation/Lines`, `/Approval`,
  `/View`). All three are spec-documented bare-array POSTs routed through the
  generic dispatcher: zero-network preview, `--data` passes through verbatim,
  execution requires `--apply --yes`, verification `spec` (never fired at the
  tenant). Live reads 2026-09-30: list 200 (223 quotes), `GET /Quotation/79`
  200.
  - Table columns corrected: `quote_number` exists in neither the spec nor
    this tenant and `total` is detail-only; the projection now uses live list
    fields (`title`, `status`, `date`). `list_key="quotes"` declared.
- **README contract rationale corrected**: the old text justified `contracts`
  being read-only with "the spec documents no `POST /Contract`" — true but
  about a path the resource does not use. It now states the real decision:
  `POST /ClientContract` exists (standard upsert), but billing-bearing client
  contracts need an explicit operator promotion decision.

## 0.11.0 - 2026-09-29

- **The bundled web front end is removed** (#19). Gone from the repository and
  the wheel: `frontend/` (React source + vitest suite), `index.html`,
  `vite.config.ts`, `tsconfig.json`, `package.json`, `package-lock.json`, and
  the committed `src/halocli/web_static/` build output. Package data is now
  just `spec/*.json`.
  - **Why:** CI has no Node step, so nothing ever ran the 6 vitest tests or
    the build — dependabot #7 bumped `vitest` ^4 → ^5 (a major) plus six other
    packages, clearing 8 lockfile vulnerabilities (4 high), with every check
    green and not one JS test executed. Removing the front end removes an
    unguarded, drifting build artifact instead of adding toolchain to police it.
  - **The Todo HTTP API is unchanged.** `halocli todo web` still serves
    `/api/todos`, `/api/clients`, `/api/tickets` and `/api/me`, docs at
    `/docs`; only static-file hosting was dropped. `/` now returns service info
    instead of the SPA shell, and the startup line says "Halo Todo API" with
    the docs URL. The API's 6 Python tests are untouched and still run in CI.
  - The shipped bundle was checked before deletion: no `nanoid`, `postcss` or
    `browserslist` code was present, so #7's advisory fixes never applied to
    anything users ran — they were dev-toolchain only.
  - The `web` extra (`fastapi`, `uvicorn`) is still required for `todo web`.

## 0.10.0 - 2026-09-29

- **New `halocli reports run <id>`** (closes #15): executes a report and prints
  `row_count`, `count`, `columns` and `items`, instead of the raw 28 MB Halo
  envelope. `--limit` (default 20) bounds the rows rendered — Halo sends every
  row regardless — and the output says when the CLI trimmed it. `--timeout`
  (default 120s) bounds the wait.
  - **`report.load_error` is now a failure**, not a silent success: Halo
    returns HTTP 200 with the SQL error buried in the payload, so a broken
    query previously looked like a healthy run. It now exits 1 with
    `category: validation` and Halo's own message.
  - **The 50,000-row cap is surfaced.** Measured against 135,148 rows of real
    data: the CLI warns that a full result is not being shown rather than
    letting a truncated set read as complete.
  - Execution failures carry an actionable `hint` for the two slow modes:
    Halo's own gateway 504s at ~60s, and a client timeout. Both were live
    failures first — a 30s profile timeout against this report rendered as
    `{"category": "unknown", "error": ""}`, which says nothing.
  - **Execution does not retry.** Halo's 504 is a gateway deadline on a heavy
    query, not a transient blip (measured ~60s to 504, repeatably); with the
    default 3 retries that clear one-minute failure became a four-minute hang.
    Verified live: one attempt, 61.5s, `category: server` with the hint.
- **New `halocli reports clone <id> --name ...`**: GETs a report, strips the
  identity fields (`id`, `guid`, `published_id`, …) so Halo creates a copy
  instead of upserting over the source, POSTs it as a one-element array, then
  **verifies by reading back** — new id/guid, SQL copied, name applied, and the
  source re-read to prove it was untouched. Verification failures exit 1
  rather than reporting success. Preview is the default and takes zero network
  calls (no profile needed); `--apply --yes` executes, matching every other
  write command.
- Both are declared as `ResourceOperation`s (so `reports --help` lists them in
  the contract format and the coverage oracle verifies them against the vendored
  spec) but carry a `handler`, because the generic dispatcher cannot express
  them. An unknown handler name fails registration loudly rather than falling
  back to generic behaviour that would silently do the wrong thing.
- `HaloClient.request()` accepts a per-request `timeout`, and
  `classify_error()` now recognises timeouts **by exception type**, not only by
  text — httpcore timeouts stringify to `""`, which is why the live failure
  rendered as an empty `unknown` error. Errors with no message fall back to the
  classified message instead of rendering `""`.
- `_capability_summary()`/`_verbs()` now account for declared operations: a
  resource whose only write is an operation (`reports clone`, `invoices pdf`)
  was advertised as "writes only via raw", telling agents a real subcommand did
  not exist.
- **Review on PR #18 caught three defects before merge**, each verified rather
  than taken on trust:
  - **Critical — a regression I had just introduced.** Passing
    `timeout=None` to httpx unconditionally is *not* "use the client default";
    it sets connect/read/write/pool all to `None`, i.e. **no timeout at all**.
    Every request that did not supply one (list, get, raw, search, MCP, todo)
    had silently lost the profile-wide timeout. Neither the suite nor a live
    smoke test could see it — MockTransport ignores timeouts and nothing in
    those runs stalled. The argument is now forwarded only when supplied, and
    a test pins it (verified to fail against the buggy form with
    `{'connect': None, ...}`).
  - A failed verification read after a successful clone POST hid the new id,
    so an operator who retried would create a second copy. It now reports the
    id, `verification: skipped`, and a warning not to retry blindly — on
    stdout, matching `_finish_write`, because losing that id to a stderr
    redirect is exactly what causes the duplicate.
  - An empty result reported no columns, though Halo echoes them in
    `availablefields` (verified present in the execution response for reports
    5/143/146, matching row keys exactly there), so `--output table` rendered
    nothing for a zero-row run.
- The suite grows 289 -> 315 tests, chiefly `tests/test_reports_commands.py`
  (both commands, their failure modes, and the contract/help registration),
  timeout-classification tests in `test_utils.py`, the timeout-forwarding test
  in `test_client.py`, and a guard in `test_packaging.py` that the suite
  imports `src/` rather than a non-editable snapshot in site-packages — twice
  this release cycle a stray `pip install .` left tests passing against a
  stale copy of the tree.

## 0.9.0 - 2026-09-29

- **Python support is now 3.12 – 3.14** (`requires-python = ">=3.12"`); 3.10
  and 3.11 are dropped, and the CI matrix runs 3.12/3.13/3.14 instead of
  3.10/3.11/3.12. Reasons, since dropping interpreters is a real cost:
  - **Python 3.10 reaches EOL on 2026-10-31** (per the PSF devguide it is
    already in security-only status), so keeping it would mean supporting a
    dead version within weeks;
  - the floor was set to 3.12 (EOL 2028-10) rather than 3.11 (EOL 2027-10) so
    the supported range has years of security coverage left;
  - **the floor is enforced, not aspirational** -- verified: installing into a
    3.11 venv fails with `Package 'halocli' requires a different Python:
    3.11.9 not in '>=3.12'`.
  - Users pinned to 3.10/3.11 should stay on **0.8.2**.
- **The MSI now embeds Python 3.14 instead of 3.10** (`release-msi.yml`).
  This is the most consequential line in this release: PyInstaller bundles the
  interpreter into `halocli.exe`, so building on 3.10 meant every per-machine
  install shipped a runtime that goes EOL on 2026-10-31. 3.14 is current
  stable (bugfix through 2030-10). PyInstaller 6.22.3 declares support for
  3.8-3.15, so this is within its supported range.
- Verified locally before changing anything: **289 tests pass on 3.13 and on
  3.14** (and on 3.11, the version being dropped), and the **MSI builds and
  smoke-tests on both 3.13 and 3.14** -- the 3.14 build producing a working
  `halocli.exe` that reported `0.8.2` under the existing smoke test.
- RELEASE.md now warns that **building the MSI from a dev environment bundles
  dev-only dependencies** into the installer: `todo_web.py` imports fastapi
  when it is installed, so a venv with `.[dev]` produces an exe containing
  fastapi/starlette/uvicorn/pytest (20.3 MB locally) while CI's clean
  `pip install . pyinstaller` produces 13.7 MB. Release artifacts come from CI.

## 0.8.2 - 2026-09-29

- **Folded four findings from live report-interface testing into the spec**,
  so the next person does not have to rediscover them by trial and error
  (cost: several 28 MB report executions and a few 400s/415s):
  - `POST /Report` now has a `summary` and a `description` documenting that
    the body must be a **JSON array** of `AnalyzerProfile` (a bare object
    returns 400, a non-JSON `Content-Type` returns 415), that omitting `id`
    creates while including it updates, and that the stored report is
    returned. *Correction to my own earlier claim: the array schema itself
    was already correct upstream — my first probe only looked for a
    top-level `$ref` and reported a gap that did not exist. What was missing
    was prose, not schema.*
  - `loadreport` on `GET /Report/{id}` is now documented as the execution
    path: it returns `report.rows` and **Halo caps results at 50,000 rows** —
    measured against 135,148 closed tickets, i.e. the report silently
    returned 37% of the data.
  - `AnalyzerProfile.properties.sql` is now documented: Halo runs report SQL
    **inside a derived table**, so a trailing `ORDER BY` is rejected unless
    the `SELECT` also specifies `TOP`/`OFFSET`/`FOR XML`.
- **The overlay applier accepts two new target shapes** (the vendor script
  itself stays stdlib-only): `$.paths[...].<method>.parameters[?@.name=='<name>'].description`
  and `$.components.schemas.<Schema>.properties.<prop>.description`, both
  with the same fill-if-missing semantics. Parameters are addressed by a
  JSONPath filter on *name*, so they survive upstream re-ordering and -- unlike
  a positional index -- remain applyable by external overlay runners.
- **The overlay's JSONPath portability claim is now proved, not commented.**
  `test_overlay_targets_are_standard_jsonpath` parses all 85 targets with
  `jsonpath-ng` (new dev-only dependency) and asserts each resolves to exactly
  one node holding its update. This matters: a target that parses but resolves
  to zero nodes would let an external runner silently skip that action while
  applying the rest, with the run still reporting success.
- `resolve_overlay_target()` was split out of `apply_overlay()` so tests can
  assert every overlay target resolves against the committed spec **without
  mutating it** - `schema.load_spec()` caches process-wide, so a mutating
  check would leak into later tests.
- Four new tests: the two new shapes fill and skip correctly, unknown
  parameter/property/schema targets fail loudly,
  `test_report_interface_prose_documented` pins all four findings (plus the
  array schema) so they cannot silently drift out of the spec, and the
  JSONPath interop test above.
- Filed #15 for the commands these findings argue for: `reports run`
  (row count, cap warning, and surfacing `report.load_error`, which Halo
  returns with HTTP 200) and `reports clone`.

## 0.8.1 - 2026-09-29

- **Fixed every MSI ever shipped (0.5.0 – 0.8.0).** The frozen `halocli.exe`
  exited 1 with `Console script entry point not found: halocli` on every
  command. `halocli_launcher.py` resolves the console script through
  `importlib.metadata.entry_points()`, which reads `halocli-*.dist-info`, but
  the PyInstaller spec only bundled data via `collect_data_files()` — which
  does **not** include dist-info. PyInstaller only *WARNs* for the missing
  data, so the build exited 0 and shipped a dead binary every time. The spec
  now calls `copy_metadata("halocli")`. Verified by rebuilding, extracting the
  MSI, and running the exe with `PATH` stripped to `System32` (no Python
  present): `halocli 0.8.1`.
- **`build-msi.ps1` smoke-tests the binary it produced** — `halocli.exe
  --version` must print the expected version or the build fails. Negative-
  tested: reverting the fix makes the build exit 1 with the launcher's error
  instead of publishing. Four new tests in `tests/test_packaging.py` fail PR
  CI if the fix is removed, commented out, or the smoke test is deleted.
- **MSI releases are gated tag-vs-release instead of by event name.** Releases
  are created by the Release workflow with `GITHUB_TOKEN`, and token-created
  releases do not fire `release: published`. Every manually-dispatched run
  therefore skipped `gh release upload` and the mtg-winget notify, leaving
  0.7.0 – 0.8.0 with **no MSI on the release page** and mtg-winget frozen at
  0.5.0. The workflow now asks whether a release *exists* for the tag: if yes
  it attaches `halocli.msi` and dispatches mtg-winget; if no it uploads the
  workflow artifact (now uploaded on every run, so a MSI is always fetchable).
- **`build-msi.ps1` no longer breaks under Windows PowerShell 5.1** when the
  caller pipes `2>&1`: PyInstaller logs to stderr, and PS 5.1 turns redirected
  native stderr into terminating errors under `$ErrorActionPreference='Stop'`.
  Native tools now run through an `Invoke-Native` wrapper. (CI uses pwsh 7,
  where this never manifested — so this only affected local builds.)
- **RELEASE.md now documents the MSI**: how it is packaged (PyInstaller
  onefile — no Python runtime, no venv, no `pip` needed on the target),
  the tag-vs-release gating, the smoke test, and how to dispatch and build it
  locally.

## 0.8.0 - 2026-09-29

- **`halocli <resource> list` now stops at 500 records by default** and reports
  it honestly: the payload carries `"truncated": true`, `"total_available"`
  and a `hint` telling you to pass `--all`. A complete result never carries
  those keys. This is a behavior change from unbounded paging — on our own
  tenant `/Tickets` holds 137,329 records, and a bare `halocli tickets list`
  previously paged for ~18 minutes (measured 0.8s/page) with no output. It now
  returns in ~4s. Opt back into the old behavior with `--all`, or set
  `--max-records`/`--max-pages` explicitly; `--all` cannot be combined with
  those flags.
- **New `halocli auth whoami`** — reports the identity the token acts as
  (`/Agent/me`) and the scope Halo actually *granted*, read from the local
  token cache rather than the profile's requested scope. Scope is fixed at
  token issuance (a refresh grant never widens it), so this is the
  authoritative answer for the token in use.
- **`auth whoami --check PATH`** (repeatable) probes endpoints with a
  read-only `GET take=1` and reports reachability, classifying failures the
  same way the CLI does. `checks_all_reachable` summarizes the batch.
- The 403 `diagnostic` now points at `auth whoami --check`, and a new README
  section documents Halo's two-layer model (application scopes **and** agent
  role, combined as AND — scopes only narrow, never widen).
- `list_all` now reports truncation explicitly through an optional caller-owned
  `stats` dict (`record_count`, `returned`, `truncated`); stopping at a limit
  is only truncation when Halo says more records exist.

## 0.7.2 - 2026-09-29

- **Removed `halocli expenses get`** — it could only ever 404. Probing the live
  tenant (read-only, 2026-09-29) showed Halo has no `GET /Expense/{id}`:
  `/Expense/1` and `/Expense/0` both answer 404 while the collection
  `/Expense` answers 403 (permission), and the official spec documents only
  the collection. The registry now sets `supports_get=False` for expenses,
  and `cli.py` honors that flag instead of registering `get` unconditionally.
  `expenses list` is unaffected (the collection route exists).
- The coverage oracle's `read_mismatches` gate now also checks
  `{endpoint}/{id}` whenever a resource promises `supports_get`, so a
  registry over-promise of this class fails CI instead of shipping a
  always-404 subcommand. All three gates remain empty.
- Fixed a latent MCP bug the above exposed: `_verbs` treated
  `supports_get=False` as "no GET at all", which would have told agents the
  expenses resource is unreadable. Every resource exposes `list`, so `GET`
  stays in `verbs`; the flag only switches the capability string between
  `list/get` and `list`.
- Tests: the enrichment suite's surfaced-pair helper now respects
  `supports_get`, letting the previous `/Expense/{id}` exception be deleted
  (no special cases); new pins cover the missing `get` command, the
  item-route oracle check, and the list-still-advertises-GET contract.

## 0.7.1 - 2026-09-28

- Enriched the vendored spec so typed consumers can actually load it.
  Upstream Halo ships 3 operationIds for 1455 operations, which made Cloudflare
  Forge resolve only 3 of 1455; after this release it resolves **1455 of 1455**
  (verified against Forge's `init()`). Two layers, both applied by
  `scripts/vendor_halo_spec.py`:
  - missing `operationId`s are synthesized deterministically as
    `{method}_{path}` (e.g. `post_invoice_pdf_id`); the 3 upstream IDs are
    preserved, IDs are unique across all 1455 operations, and re-running the
    refresh is a no-op;
  - new committed overlay `src/halocli/spec/halo_overlay.json`
    (OpenAPI Overlay 1.0.0, 81 actions) fills `summary`/`description` for
    every surfaced operation, applied fill-if-missing so upstream prose is
    never overwritten. 1041 -> 1001 operations missing descriptions; all
    operations reachable from the resource registry are complete.
- `halocli search` results now carry synthesized `operationId`s and curated
  summaries (e.g. `POST /Invoice/PDF/{id}` -> `post_invoice_pdf_id`,
  "Render an invoice as a PDF"), so the operation payloads agents see in
  `halo_search` / `halocli search` are self-describing.
- New enforcement in `tests/test_spec_enrichment.py` (10 tests): every
  operation has a unique rule-conforming operationId, every surfaced
  operation has id + summary + description, overlay targets exist in the
  spec, and fill-if-missing / loud-failure semantics are pinned. Registry
  growth now fails CI until the overlay is extended.

## 0.7.0 - 2026-09-28

- Added first-class commands for 22 nested operations across three resources
  (`tickets` x7, `invoices` x5, `attachments` x10), declared as
  `ResourceOperation` metadata and generated into subcommands: e.g.
  `halocli invoices pdf 42 --save invoice.pdf`, `halocli tickets zapier`,
  `halocli attachments get-image 7`. Path arguments are arity-checked and
  URL-quoted; reads never take `--apply/--yes`; writes preview by default
  (zero network, no profile needed) and require `--apply --yes` to execute.
  Binary responses (PDFs, images) are never dumped into JSON — pass
  `--save PATH` to write them to a file.
- Multipart operations (e.g. `attachments upload-image`) accept `--file` and
  send the spec-declared `multipart/form-data` field `file`.
- Every operation carries honest verification provenance (`live`,
  `live:403`, `live:404`, `live:500`, `route-verified`, `spec`) shown in `--help`,
  recorded from probing the real tenant on 2026-09-28 — writes are never
  fired at a tenant without an operator.
- The coverage oracle gained an `operation` classification (declared
  nested ops count as first-class) plus an `operation_mismatches` gate that
  fails `--check` when a declared operation's path or method is missing
  from the spec: first-class coverage 125 -> 147 operations (8.6% -> 10.1%),
  candidates 361 -> 358 (Attachment, Tickets and Invoice fully declared).
- MCP `halo_search`/`halo_resources` now surface operations (`operations`
  entries with name/method/path/write, `matched_operations` on search hits),
  so agents can discover e.g. `pdf` and execute it through `halo_execute`
  by passing the operation's path — still exactly three tools.

## 0.6.0 - 2026-09-25

- Vendored the official HaloPSA REST API v2 OpenAPI specification
  (`src/halocli/spec/halo_openapi.json`, 927 paths) with a re-runnable
  `scripts/vendor_halo_spec.py` refresh script.
- Added `halocli search`, offline discovery across the resource registry and
  the vendored spec, and `halocli raw` spec validation (unknown endpoints and
  missing required body fields are refused by default; `--no-validate`
  bypasses it, warnings pass through as `spec_warnings`).
- Added first-class write commands for the nine resources with write metadata:
  `create`, `update`, `delete` are preview-by-default dry runs that make zero
  network calls, and require `--apply --yes` to execute (matching `raw`).
  All nine support create, update and delete. `contracts` stays read-only
  because the vendored spec documents no `POST /Contract` (only
  `POST /ClientContract` and `POST /SupplierContract`, whose semantics
  differ). A create payload containing a concrete `id` is rejected — Halo
  treats POST-with-id as an update — and the preview shows every field that
  apply will send, with declared preview fields ordered first.
- Added `halocli serve`, a code-mode MCP server (newline-delimited JSON-RPC
  over stdio, stdlib only) exposing exactly three tools — `halo_search`,
  `halo_execute`, `halo_resources` — instead of one tool per Halo operation.
  Non-GET calls require `apply: true` and responses are bounded at 40k chars.
  Tools advertise MCP annotations (`readOnlyHint` etc.) so hosts can gate
  writes without prompting on discovery calls — e.g. Codex's `writes`
  approval mode.
- Added a coverage oracle (`scripts/coverage_report.py`) that diffs the
  vendored spec against the resource registry offline: first-class coverage
  percentages, uncurated roots ranked as curation candidates, and both
  mismatch directions — `write_mismatches` (write metadata pointing at
  endpoints the spec lacks, the `/Contract` bug class; `--check` is a CI
  gate) and `read_mismatches` (registry endpoints absent from the spec).
  Test-pinned so a spec refresh cannot silently change the state.
- Fixed three registry endpoints that returned 404 against the live
  tenant (verified 2026-09-28): `contracts` `/Contract` → `/ClientContract`
  (list 200; detail 401 for agents without contract-module view rights),
  `opportunities` `/Opportunity` → `/Opportunities` (correct path; 403
  without Sales-module permission), `projects` `/Project` → `/Projects`
  (200; Halo exposes projects through the fault schema, rows carry
  `summary`, so the table fields follow). All three are now spec-documented
  and the oracle's `read_mismatches` list is empty.
- Added multipart upload and binary-safe responses to `HaloClient`
  (`files=`/`data=` passthrough, `download()`, bytes payloads for
  non-JSON content types such as attachments, report exports and PDFs).
- Isolated the test suite from ambient machine state: real config profiles,
  `HALO_*` environment variables, the Windows Credential Manager keyring, and
  the browser/OAuth callback are all faked or redirected per test.
- Fixed JSON output being corrupted by terminal soft-wrapping when piped, so
  `halocli ... | jq` is now reliable.

## 0.5.0 - 2026-04-27

- Added `halocli todo web`, a local-first FastAPI/Vite React Todo web UI over
  Halo appointment-backed tasks.
- Added normalized Todo API routes for listing, creating, updating, completing,
  and noting tasks, preserving the HaloCLI metadata marker in `note_html`.
- Added client/ticket picker APIs and 0-duration Halo time-entry-backed work
  logs for Todo updates.
- Added Todo work-log history reads from Halo time entries.
- Added the optional `web` package extra for FastAPI and Uvicorn.

## 0.4.0 - 2026-04-26

- Added a central Halo resource registry.
- Expanded first-class read commands across common HaloPSA operational,
  business, and admin resources.
- Added generic `get` commands for registry resources.
- Added resource-specific default table fields.
- Kept first-class writes limited to the specialized `todo add` command and
  guarded raw requests.
- Kept live Microsoft To Do auth optional while preserving JSON preview.

## 0.3.4 - 2026-04-24

- Fixed Python 3.10 compatibility by replacing `enum.StrEnum` usage.

## 0.3.3 - 2026-04-24

- Added GitHub Actions CI across Windows, macOS, and Linux.
- Added tagged GitHub Release builds with wheel, source distribution, and
  CycloneDX SBOM artifacts.
- Added package metadata checks with `twine check`.
- Added dependency auditing with `pip-audit`.
- Added release checklist documentation.
- Made CLI tests less sensitive to terminal rendering differences across
  operating systems.

## 0.3.2 - 2026-04-24

- Added standalone HaloPSA CLI package with JSON-first command output.
- Added client-credentials auth and experimental interactive Halo OAuth login.
- Added discovery for Halo authorization-code endpoints.
- Added guarded raw requests that require `--apply --yes` for write methods.
- Added OS secure token storage reporting for Windows Credential Manager/DPAPI
  and macOS Keychain.
- Added third-party prior-art notice for `netaryx/pyhalopsa`.
- Added GPL-3.0-only licensing.
