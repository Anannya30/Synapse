# Phase 5 — GitHub issue approvals

## Scope

The existing planner, PostgreSQL DAG, StepExecutor for reads and WorkflowWorker remain in use. The signed Supabase subject scopes discovery and decisions. The worker gets identity from the persisted workflow. This policy covers GitHub only. Local development notes and filesystem connectors keep their existing behavior.

| Risk | GitHub operations |
|---|---|
| READ | list_authorized_repositories, get_file_contents, list_commits, get_commit, list_issues, issue_read (get), list_pull_requests |
| WRITE | issue_write with method create or update |
| BLOCKED | All other operations and unknown methods |

The [upstream MCP schema](https://github.com/github/github-mcp-server/blob/main/pkg/github/issues.go) supports additional parameters that SYNAPSE rejects. Create requires owner, repo and title. Body is optional. Update requires owner, repo, issue_number and at least one of title or body. No assignees, state, labels, parent changes or pull requests. The update preflight checks the issue URL, number and absence of pull_request through the App user token. Read sessions remain on the read-only endpoint. Discovery and execution use short-lived separate Streamable HTTP sessions restricted to issue_write, only when the installation grants Issues write access and user-visible repositories exist. GitHub enforces the user's actual ability to modify the issue. Discovery cannot guarantee the provider will accept a particular edit.

## Approval and recovery

Migration bc95761f422e adds approvals after ab739c84d126. One operation UUID is unique per workflow step, with a second unique constraint on workflow and logical step. The worker resolves Phase 3 data, validates both local and discovered schemas, checks authorization, then commits the exact JSON and AWAITING_APPROVAL together. It closes the write session and releases the worker. Independent ready branches continue. Approval is per step, including repeated identical operations. A failed dependency never unlocks its children.

PENDING can become APPROVED, REJECTED, EXPIRED or INVALIDATED. Approval returns the step to PENDING. Rejection and expiration fail the step. APPROVED can still expire or be invalidated before dispatch. APPROVAL_TTL_SECONDS defaults to 900 from creation. The canonical SHA-256 input is UTF-8 JSON with sorted keys, compact separators, preserved Unicode and no nonfinite numbers. A second digest binds the operation, workflow, physical and logical step, owner, integration, credential generation, installation, tool, repository, argument digest and deadline. This detects changes under a trusted backend and database. A privileged database operator could change both record and hash. Token rotation conservatively invalidates pending work.

The worker re-resolves inputs, rechecks live access and locks the step, approval and grant before committing STARTED. Only the transaction that moves READY to STARTED may send. SUCCEEDED requires a matching issue URL. The worker stores only the URL and number. A definitive rejection fails the write. A timeout, malformed receipt, or loss of a worker after STARTED is UNCERTAIN. A lost worker before STARTED can be reclaimed after the existing ten-minute stale claim interval if approval is still valid. The API periodically wakes the burst worker for recovery when GitHub is configured. STARTED older than three minutes is treated as uncertain. No database transaction can revoke a request already sent to GitHub.

[GitHub issue creation](https://docs.github.com/en/rest/issues/issues#create-an-issue) has no documented caller-supplied idempotency key. MCP does not guarantee deduplication. A visible or hidden body marker can be copied, edited or removed and search can be delayed. No automatic reconciliation or exactly-once guarantee is claimed. For UNCERTAIN, record the operation ID, author, repository and time. Check open and closed issues, issue history and notifications against the approved text. Record the observed URL or unresolved result in your incident notes. Do not resubmit if there is any doubt. The original step stays quarantined. No API resets a sent operation. Any separately requested replacement requires fresh approval.

## HTTP and audit

Use existing Supabase bearer authentication. GET /approvals lists the caller's records. GET /approvals/{id} shows the exact arguments, times, actor, decision and execution state. POST /approvals/{id}/approve takes no arguments. POST /approvals/{id}/reject optionally accepts {"reason":"cancelled"}. Successful decisions return 200. Missing authentication returns 401, missing or foreign records 404, conflicting decisions 409 and expired decisions 410. Decisions lock rows. The dashboard renders text and disables repeated clicks. Workflow events capture approval requests, decisions, invalidation, expiry, duplicate prevention, write start, success, failure and uncertainty. Events inherit owner visibility and have no client mutation route. Secret filtering is defensive. Do not put credentials into issue text or workflow prompts. Approved issue contents are retained in PostgreSQL and sent to GitHub.

## Local migration and verification

Stop the API and standalone workers. Use the Phase 2 local cluster only with local PostgreSQL authentication configured. Confirm the port and data directory before continuing. From PowerShell at the project root run

~~~powershell
$ErrorActionPreference = 'Stop'
$env:Path = "C:\Program Files\PostgreSQL\18\bin;$env:Path"
$env:DATABASE_URL = 'postgresql://synapse@127.0.0.1:55983/synapse_test'
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
$env:ALLOWED_ORIGINS = 'http://localhost:3000'
$local = @('-h','127.0.0.1','-p','55983','-U','synapse','-d','synapse_test')
psql @local -X -c 'SELECT current_database(), inet_server_addr(), inet_server_port(), current_setting(''data_directory'');'
if ($LASTEXITCODE) { throw 'Check the local cluster' }
~~~

After confirming this is the intended development cluster, keep the backup private and outside Git. It contains application data and encrypted grants.

~~~powershell
$backup = Join-Path $HOME ("synapse-before-phase5-" + (Get-Date -Format yyyyMMdd-HHmmss) + ".dump")
pg_dump @local -Fc -f $backup
if ($LASTEXITCODE) { throw 'Backup failed' }
pg_restore --list $backup | Out-Null
if ($LASTEXITCODE) { throw 'Unreadable backup' }
uv sync --locked
if ($LASTEXITCODE) { throw 'Dependency sync failed' }
uv run --locked alembic current
if ($LASTEXITCODE) { throw 'Cannot read current revision' }
uv run --locked alembic upgrade head
if ($LASTEXITCODE) { throw 'Migration failed' }
uv run --locked alembic check
if ($LASTEXITCODE) { throw 'Schema drift' }
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-access-log
~~~

In a second terminal run `python -m http.server 3000 --bind 127.0.0.1 --directory ui`. Keep Phase 4's existing backend configuration and encryption key.

1. In GitHub Settings → Developer settings → GitHub Apps → your development App → Permissions & events, change only repository Issues to Read and write. Save. Under the installation owner's Settings → Applications → Installed GitHub Apps → Configure, review and accept the changes as an installation admin. Use one disposable repository with Issues enabled and no sensitive content or notification automations.
2. Open http://localhost:3000/landing.html and sign in. Disconnect and reconnect GitHub. Check the JSON response of GET /integrations/github/tools for github::issue_write and all previously authorized reads.
3. Ask “Create an issue in OWNER/REPO titled SYNAPSE-P5-UNIQUE with body Approval test.” Substitute a fresh unique label. Check the dashboard arguments. Search open and closed issues before approving. Expect zero matches. Refresh the dashboard and verify the request survives.
4. Only if you intend a real write, approve once. Check one matching issue, the returned URL and the approval and workflow history. Refresh again and check there is still exactly one match.
5. Repeat with a different title and reject. Verify zero matches and a rejected decision. Try a title-only update to the first issue and inspect the exact number and change before deciding.
6. Ask “Read README.md from OWNER/REPO, then create an issue titled SYNAPSE-P5-MIXED with the fixed body Read check finished, depending on the read.” Verify the automatic read succeeds and the issue waits. Reject to avoid another write. For a dynamic check, reference the first authorized repository's name from list_authorized_repositories as the proposed title and verify the resolved text before rejecting.

## Verification record

The combined offline suite passed 315 tests (281 existing and 34 Phase 5) in 300.34 seconds, excluding the live Gemini module. The crash recovery test exposed an extra commit in cleanup during an earlier run. Removing that commit fixed it without changing assertions. Ruff passed, standard MyPy passed across 69 source files, and Node checked dashboard syntax. Disposable loopback PostgreSQL clusters passed upgrade, downgrade to d74a361e982f, re-upgrade and Alembic consistency checks. The source copies excluded .env and used the tracked MCP configuration with simulated credentials. All disposable servers were stopped.

No live issue writes, browser approval checks or changes to the verified local database were performed. Verify actual MCP discovery, receipts and dashboard behavior using the procedure above before relying on writes.
