# SYNAPSE Phase 2 ? GitHub App connection

This connects a GitHub account and verifies an installation. It does not
enable GitHub tools, authorize a workflow, or deploy anything.

## Register a development App

1. In GitHub open **Settings ? Developer settings ? GitHub Apps ? New GitHub App**.
   Use a unique name. For an organization use its Settings and Developer settings.
   Set **Homepage URL** to `http://localhost:3000/`.
2. Under **Identifying and authorizing users** set **Callback URL** to
   `http://localhost:8000/integrations/github/callback`. Keep user token
   expiration enabled. Leave **Request user authorization (OAuth) during
   installation** and **Enable Device Flow** off.
3. Under **Post installation** set **Setup URL** to
   `http://localhost:8000/integrations/github/setup`. Leave **Redirect on
   update** off. Under **Webhook** uncheck **Active**. There is no webhook receiver.
4. Leave all optional repository, organization and account permissions at
   **No access**. Keep only the mandatory read-only repository metadata.
   No email, contents, issues or write access is needed. Select **Only on
   this account** for private local testing. To test a shared organization
   installation use an organization-owned App and two authorized members.
   Prefer selected test repositories when installing.
5. Click **Create GitHub App**. On General copy the numeric App ID, the
   client ID and the App slug from its public page URL
   `github.com/apps/<slug>`. Click **Generate a new client secret** and
   save it in your backend secret store. Under **Private keys** choose
   **Generate a private key**. Store the PEM outside the repository, UI and
   filesystem MCP workspace. Do not paste secrets into chat, console logs
   or screenshots. Never commit a PEM.

GitHub references: [registration](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app),
[setup URL](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/about-the-setup-url),
[installation state](https://docs.github.com/en/apps/sharing-github-apps/sharing-your-github-app),
[OAuth and PKCE](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app).

## Local setup

Use the same hostname throughout. The local dashboard and API are two
origins on the same site. The browser-bound flow requires cookies, a
credentialed connect request and the explicit dashboard origin in
ALLOWED_ORIGINS. Do not mix localhost with 127.0.0.1 in browser URLs.
The bind address and local database address may be 127.0.0.1.

Add the following **backend-only** settings to the ignored local .env.
Replace angle-bracket placeholders. Leave existing Supabase settings alone.
The private key is provided separately in PowerShell. Alternatively a
quoted multiline PEM or one with literal backslash-n separators is supported.

```dotenv
GITHUB_APP_ID=<numeric App ID>
GITHUB_APP_SLUG=<slug>
GITHUB_CLIENT_ID=<client ID>
GITHUB_CLIENT_SECRET=<client secret>
GITHUB_CALLBACK_URL=http://localhost:8000/integrations/github/callback
GITHUB_DASHBOARD_URL=http://localhost:3000/dashboard.html
```

Stop the older Uvicorn process in its own terminal with Ctrl+C. Use a fresh
PowerShell session. This reuses the isolated local cluster created during
Phase 1. If its key or data directory is missing, create a fresh disposable
cluster using the [Phase 1 runbook](phase_1.md#local-powershell-runbook).
Never fall back to a hosted DATABASE_URL for these checks.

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
$env:SYNAPSE_TEST_DATABASE_URL = $env:DATABASE_URL
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
uv sync --frozen
if ($LASTEXITCODE) { throw 'Dependency sync failed' }
uv run --locked alembic upgrade head
if ($LASTEXITCODE) { throw 'Migration failed' }
uv run --locked alembic check
if ($LASTEXITCODE) { throw 'Schema mismatch' }
$env:GITHUB_APP_PRIVATE_KEY = Get-Content -Raw -LiteralPath (Read-Host 'Full path to the GitHub App PEM')
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Restart after changing settings. Missing or invalid configuration disables
connect without disabling filesystem or notes. Keep the terminal open and
clear its private key variable after stopping the server with
`Remove-Item Env:GITHUB_APP_PRIVATE_KEY`. If the frontend is already running,
refresh it. Otherwise in a second terminal run the following.

```powershell
Set-Location C:\Users\Anannya\mcp\mcp-gateway
python -m http.server 3000 --bind 127.0.0.1 --directory ui
```

## Verify with a real account

1. Open http://localhost:3000/ and log in with a confirmed Supabase account.
   Check http://localhost:8000/health and the dashboard GitHub section.
2. Choose **Connect GitHub**. Authorize the test App. With zero installations,
   select the test account and repositories on GitHub and install it.
   Complete the second OAuth redirect. Approval requests pending an admin
   are not installations. Retry from the dashboard after approval.
3. For one existing accessible installation, OAuth alone suffices. For
   several, expand **Choose an existing installation** before connecting
   and enter the numeric ID from the end of the installation Configure URL
   under GitHub Settings ? Applications ? Installed GitHub Apps.
   Ambiguous selection fails closed. A supplied ID never grants access.
4. Confirm the dashboard shows the verified @login after refresh. In the
   Network panel check GET /integrations/github/status for active and GET
   /integrations for the GitHub row. Do not copy request headers or callback
   URLs. Changing the dashboard query string cannot activate anything.
5. Use a different browser profile with a second SYNAPSE account. Verify
   the first user's username and integration are absent. Disconnecting
   from the second account must not affect the first.
6. Disconnect as the first user. Expect a disconnected status, no username
   and the GitHub App still installed. Reconnect with the same installation.
   Test cancellation on a later attempt and retry. A callback is single-use.
   Closing GitHub without a callback leaves pending until retry or disconnect.

## API and state machine

| Path under /integrations/github | Authentication and response |
| --- | --- |
| POST /connect | Supabase bearer. Optional JSON containing installation_id as a decimal string. Returns authorization_url and sets an HttpOnly SameSite=Lax cookie. Active returns 409. Unconfigured returns 503. |
| GET /callback | OAuth code, state and browser cookie. Redirects via 303 to installation or the fixed dashboard. |
| GET /setup | Installation state, cookie and candidate installation_id. Rotates to a new OAuth URL. |
| GET /status | Supabase bearer. Returns configured, status and nullable username. Reads local state. |
| POST /disconnect | Supabase bearer. Clears local association and attempts and evicts the local cache. Idempotent 204. |

The migration d74a361e982f follows 8b21db44eb17. It adds only
github_authorization_attempts with an owner/provider foreign key and one
rotating slot per owner. Downgrading only this revision drops the attempt
table and invalidates outstanding links. Existing integration rows survive.
Use downgrade solely on a disposable database.

Each stage lasts ten minutes. The random browser cookie lasts thirty minutes
and is Secure on HTTPS. PostgreSQL stores SHA-256 digests of state and cookie,
stage, owner, provider, candidate ID and timestamps. The S256 PKCE verifier
is derived via HMAC from cookie and state, so no plaintext verifier is stored.
The atomic conditional UPDATE RETURNING consumes the matching stage before
outbound calls. The next stage rotates the digest. A new connect supersedes
an unfinished attempt. A row lock and a second digest check prevent delayed
responses from overriding disconnect or a newer attempt.

GitHub OAuth returns a temporary user token. The backend fetches /user and
/user/installations, checks the chosen ID and App ID, and independently checks
/app/installations/{id} with an App JWT. Only verified, unsuspended results
activate the row in the same transaction as writing the user ID, login,
account type and installation ID. User access and refresh tokens are discarded.
Storage failures roll back activation. The callback must be restarted.
GitHub failures produce a fixed failed redirect. Unknown states cannot
change another record. The dashboard always re-reads server state.
ASGI middleware removes callback query strings from Uvicorn request targets.
Disable query logging in any upstream proxy or tracing system as well.

## Token boundary and limitations

[App JWTs](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-json-web-token-jwt-for-a-github-app)
use RS256, client ID, iat minus 60 seconds and exp plus 540 seconds.
[Installation tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-an-installation-access-token-for-a-github-app)
are generated on internal demand only. No endpoint returns one. The in-process
cache holds at most 256 owner/integration/installation/connection-time keys.
Striped asyncio locks serialize refresh. Reuse checks database ownership,
active status, installation availability and actual expires_at with a
60-second margin. Refresh happens on demand. Cache entries are never persisted.
Separate processes recheck the database before reuse. There is no distributed
cache, remote uninstall, remote token revocation or webhook listener.

The dashboard reports local status. Suspended or missing installations are
detected during verification or internal token use. Confirmed removal or
suspension changes an existing active connection to error on token lookup.
Permission failures, rate limits, malformed responses and timeouts fail
closed. Retry from the dashboard. There is no background polling.
The installation list is bounded to 100 pages and authorization to 45 seconds.

An installation token represents App permissions across the installation.
It does not prove the individual user can access a particular repository.
Do not use it for workflow execution without renewed user and repository
authorization. Future file reads may require Contents read access. Issue
creation may require Issues write access. Neither is requested here. The API
and burst worker omit the legacy global GitHub PAT server.

## Automated checks

In the configured local test terminal, before setting any real App key,
run the following. The migration tests create and drop random child databases
and require local CREATEDB. The GitHub suite uses generated signing keys and
mock HTTP. The Phase 1 notes test uses real local MCP processes.

```powershell
uv run --locked pytest tests/test_github.py -q
uv run --locked pytest tests/test_phase1.py -q
uv run --locked mypy .
uv lock --check
node --check ui/dashboard.js
```

For the remaining regression tests use a fresh local test database and a
temporary working directory containing the two local server scripts and a
copy of config/mcp-servers.prod.yaml named config/mcp-servers.yaml.
Some older tests hard-code that path. Use cached MiniLM weights with
HF_HUB_OFFLINE=1 and exclude test_gemini_api.py, test_phase1.py and
test_github.py. The live Gemini suite is separate.
