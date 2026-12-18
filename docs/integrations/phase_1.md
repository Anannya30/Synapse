# SYNAPSE integration ownership

```text
Authenticated client
  -> FastAPI integration router
  -> Supabase JWT verification
  -> Integration service
  -> Integration repository
  -> Neon PostgreSQL
```

Use Workflow's String(200) owner representation without a cross-database FK.
The UUID primary key supports point lookups with an additional owner predicate.
The unique (user_id, provider) B-tree covers owner lists and provider lookup.
Keep the caller responsible for transaction scope, with one session per task.
Use targeted ON CONFLICT for creation and refresh locked rows before transitions.
Only pending may become active via trusted verification. Pending and active may
fail, errors and disconnected rows may restart, and any state may disconnect.

## Persistence and policy

Revision `8b21db44eb17` follows `1a196a444dcc`. UserIntegration has an
application-generated UUID primary key, user_id (200), provider (40), status
(20), nullable provider_account_id, provider_username and installation_id (255
each), JSONB provider_metadata and four timezone-aware timestamps. PostgreSQL
defaults created_at and updated_at to now. SQLAlchemy updates updated_at with
clock_timestamp on change. Raw SQL writers must manage updates themselves.
Only id and the owner/provider pair are unique. Shared installations and
usernames confer no authority. There is no cross-database foreign key.

The service module supplies pure validation functions. IntegrationRepository
calls them directly to enforce the same rules for every internal writer.
The router owns public serialization. Use
`async with SessionLocal.begin() as session` for writes. Let exceptions leave
the block for rollback. A targeted ON CONFLICT turns only the owner/provider
conflict into DuplicateIntegrationError without aborting the transaction.
SELECT FOR UPDATE and populate_existing refresh stale rows before validating
changes. Lookups and locks include user_id. Lists sort by created_at then id.
Missing or foreign records return None for detail reads and raise
IntegrationNotFoundError for writes. This isolation depends on the application.
Database administrators still need appropriate access controls.

PostgreSQL and application checks require canonical `github` and restrict JSONB
to {} or account_type equal to User or Organization. Owners cannot be blank.
To add another provider, extend provider_name and the metadata policy, migrate
both checks and test provider-specific verification before enabling use.

| Current state | Allowed next states |
| --- | --- |
| pending (default) | active through record_verified_connection only, error, disconnected |
| active | error, disconnected |
| error | pending, disconnected |
| disconnected | pending, disconnected (no-op) |

Other transitions raise InvalidTransitionError. Verification sets connected_at.
Disconnection sets disconnected_at and retains the row. Restart clears both.
There is no live verifier yet. No state currently enables tool execution.
Disconnection does not revoke any external grant.

## HTTP contract

Both GETs require an ES256 Supabase Bearer JWT with the configured project issuer,
authenticated audience and role, expiry and canonical UUID subject. Anonymous
users are rejected. Only the verified subject establishes ownership.
`GET /integrations` returns `{"integrations":[]}` or a populated list.
`GET /integrations/{integration_id}` returns one object containing id, provider,
status and the four timestamps. Account details and metadata stay internal.
Missing or invalid authentication returns 401, malformed UUID 422, absent or
unowned record 404, and unavailable storage or unreachable JWKS 503.

## Local PowerShell runbook

Use a new local PostgreSQL 18 cluster in a fresh shell. Stop any previous
test cluster on port 55983 first. The commands stop if the port is occupied.
The project .env supplies the Supabase and Gemini settings. Explicit process
settings take precedence. Never substitute a shared or hosted database here.

```powershell
Set-Location C:\Users\Anannya\mcp\mcp-gateway
$ErrorActionPreference = 'Stop'
uv sync --frozen
if ($LASTEXITCODE) { throw 'Sync failed' }
$env:Path = "C:\Program Files\PostgreSQL\18\bin;$env:Path"
$dir = Join-Path $env:TEMP ("synapse-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $dir | Out-Null
$env:PGPASSWORD = [guid]::NewGuid().ToString('N')
$env:PGPASSWORD | Set-Content "$dir/key" -Encoding ascii
initdb -D "$dir/data" -U synapse --auth=scram-sha-256 --pwfile="$dir/key" -E UTF8 --locale=C
if ($LASTEXITCODE) { throw 'initdb failed' }
Remove-Item -LiteralPath "$dir/key"
pg_ctl -D "$dir/data" -l "$dir/log" -o "-p 55983 -h 127.0.0.1" -w start
if ($LASTEXITCODE) { throw 'Local cluster did not start' }
createdb -h 127.0.0.1 -p 55983 -U synapse synapse_test
if ($LASTEXITCODE) { throw 'Local database creation failed' }
$env:DATABASE_URL = 'postgresql://synapse@127.0.0.1:55983/synapse_test'
$env:SYNAPSE_TEST_DATABASE_URL = $env:DATABASE_URL
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
uv run alembic upgrade head
if ($LASTEXITCODE) { throw 'Migration failed' }
uv run alembic check
uv run pytest tests/test_phase1.py -q
uv run uvicorn services.api.main:app --host 127.0.0.1 --port 8000
```

The explicit test URL must target 127.0.0.1, have no query options and name
synapse_test with an optional underscore and lowercase alphanumeric suffix.
Without it, database fixture tests skip. Migration tests require CREATEDB and
create and drop their own random child databases. The suite signs ephemeral
JWTs with mocked JWKS and uses real notes MCP with a deterministic planner.

In a second terminal run the following.

```powershell
Set-Location C:\Users\Anannya\mcp\mcp-gateway
python -m http.server 3000 --bind 127.0.0.1 --directory ui
```

Open http://localhost:3000 and sign in with a development account. In a
third PowerShell window use a development token without echoing it.

```powershell
$api = 'http://127.0.0.1:8000'
Invoke-RestMethod "$api/health"
$secret = Read-Host 'Development JWT' -AsSecureString
$headers = @{Authorization = 'Bearer ' + [Net.NetworkCredential]::new('', $secret).Password}
try {
    $items = (Invoke-RestMethod "$api/integrations" -Headers $headers).integrations
    $items.Count
    $id = if ($items.Count) { $items[0].id } else { [guid]::NewGuid() }
    Invoke-RestMethod "$api/integrations/$id" -Headers $headers
} finally {
    Remove-Variable headers,secret
}
```

Expect zero and HTTP 404 on a fresh database. Stop Uvicorn with Ctrl+C.
In the first terminal use `uv run pytest tests/test_phase1.py -k "api or security" -q`
for positive and cross-user fixtures. Stop PostgreSQL using
`pg_ctl -D "$dir/data" -m fast -w stop` before closing that terminal.

## Release and future work

Before any separate production rollout verify the target, take a backup,
rehearse on a staging branch, confirm the previous revision, apply
`uv run alembic upgrade head` and run `uv run alembic check` before serving
the new endpoints. Downgrading to 1a196a444dcc drops all integration data.
Exercise downgrade only on disposable databases. Check actual Supabase JWTs,
CORS and dashboard history in staging. No Render startup, Vercel, worker
schedule or credential changes are required.

Phase 2 still needs GitHub authorization, callback state, installation and
ownership verification, credential handling and external revocation. Later
per-user MCP execution must isolate sessions. The optional local global PAT
would expose one account's permissions across users. Keep it out of shared
deployments. The production registry includes only filesystem and notes.

## Live login and owner checks on the recovered local database

Use a fresh PowerShell terminal. This procedure reuses the temporary cluster
from the verification run. If it no longer exists use the new-cluster setup
above. The browser contacts Supabase for sign-in and the API fetches its
public signing keys. All application data stays in local PostgreSQL.

```powershell
Set-Location C:\Users\Anannya\mcp\mcp-gateway
$ErrorActionPreference = 'Stop'
$env:Path = "C:\Program Files\PostgreSQL\18\bin;$env:Path"
$d = Join-Path $env:TEMP 'synapse_8b21db44'
$env:PGPASSWORD = Get-Content "$d/key"
pg_ctl -D "$d/data" status
if ($LASTEXITCODE -eq 3) {
    pg_ctl -D "$d/data" -l "$d/log" -o "-p 55983 -h 127.0.0.1" -w start
}
if ($LASTEXITCODE) { throw 'Check the local cluster' }
$actual = psql -X -w -h 127.0.0.1 -p 55983 -U synapse -d synapse_test -Atc 'SHOW data_directory'
if ($LASTEXITCODE -or [IO.Path]::GetFullPath($actual) -ne "$d\data") {
    throw 'Unexpected PostgreSQL cluster'
}
$env:DATABASE_URL = 'postgresql://synapse@127.0.0.1:55983/synapse_test'
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
uv sync --frozen
if ($LASTEXITCODE) { throw 'Sync failed' }
uv run --locked alembic current
if ($LASTEXITCODE) { throw 'Check local database' }
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000
```

Confirm the revision is 8b21db44eb17. In a second terminal run
`python -m http.server 3000 --bind 127.0.0.1 --directory ui` from the repository
root. Open http://localhost:3000 in a private window and sign in with an existing
confirmed development account. The dashboard should load. In Developer Tools,
check that GET /workflows returns 200. Local history may be empty.

Run this in the dashboard console. It prints HTTP status and response data
only. Do not share the token, request headers or network exports.

```javascript
async function checkIntegration(id = "") {
  const token = localStorage.getItem("synapse_token");
  if (!token) throw new Error("Sign in first");
  const path = id ? "/" + encodeURIComponent(id) : "";
  const r = await fetch("http://localhost:8000/integrations" + path, {
    headers: { Authorization: "Bearer " + token }
  });
  const data = await r.json();
  console.log(r.status, data);
  return data;
}
const list = await checkIntegration();
if (list.integrations?.length) await checkIntegration(list.integrations[0].id);
await checkIntegration(crypto.randomUUID());
console.log((await fetch("http://localhost:8000/integrations")).status);
```

Expect 200 for the list, 200 for a listed record, 404 for the unknown ID and
401 without the header. A fresh database returns an empty list.

### Optional positive fixture for a fresh local database

Stop Uvicorn with Ctrl+C. In the same configured terminal, use the test user's
UUID from the trusted Supabase Authentication Users view. Reading this ID
requires project access. This local fixture is a pending record only. Never
use a token, email, external username or password as the UUID.

```powershell
$env:FIXTURE_OWNER = Read-Host 'Development account UUID'
@'
import asyncio, os
from uuid import UUID
from packages.runtime.database import SessionLocal, engine
from packages.runtime.integration_repository import IntegrationRepository

async def seed():
    url = engine.url
    if (url.host, url.port, url.database) != ("127.0.0.1", 55983, "synapse_test") or url.query:
        raise RuntimeError("Unexpected database")
    try:
        async with SessionLocal.begin() as session:
            row = await IntegrationRepository(session).create_integration(
                str(UUID(os.environ["FIXTURE_OWNER"])), "github"
            )
        print(row.id)
    finally:
        await engine.dispose()

asyncio.run(seed())
'@ | uv run --locked python -
Remove-Item Env:FIXTURE_OWNER
if ($LASTEXITCODE) { throw 'Fixture was not created' }
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000
```

Run `await checkIntegration()` again and use the printed **integration UUID**
with `await checkIntegration("REPLACE_WITH_INTEGRATION_UUID")`. Expect 200
and pending. In another browser profile sign in as a different test account,
run the console snippet and request that same integration UUID. Expect 404
and no match in the second account's list. The fixture persists locally.
To remove just the created fixture, stop Uvicorn and run the following in
the configured terminal with the exact integration UUID printed above.

```powershell
$id = [guid](Read-Host 'Created integration UUID')
psql -X -w -h 127.0.0.1 -p 55983 -U synapse -d synapse_test -c "DELETE FROM user_integrations WHERE id = '$id' AND provider = 'github' AND status = 'pending'"
```

Check for DELETE 1. Stop the local servers with Ctrl+C and optionally stop
PostgreSQL using `pg_ctl -D "$d/data" -m fast -w stop`. Close the terminal
to discard its local settings.
