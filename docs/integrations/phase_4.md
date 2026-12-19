# Phase 4 — User-specific GitHub reads

**Partially complete.** Live GitHub authorization, discovery, file reads and multi-account isolation still need developer verification. Use a development App only.

## Trust and transport

Use the official [remote Streamable HTTP server](https://github.com/github/github-mcp-server/blob/main/docs/remote-server.md) at https://api.githubcopilot.com/mcp/readonly with a user bearer, X-MCP-Readonly and X-MCP-Tools. Disable redirects and environment proxies. [Maintainer discussion of App user tokens](https://github.com/github/github-mcp-server/issues/1333) supports this choice. [Installation authentication](https://github.com/github/github-mcp-server/issues/696) alone cannot establish a user's current rights. Local stdio would need a binary or container and a separate process and credential environment per authorization context. This implementation uses neither a shared PAT nor an installation bearer for workflow calls.

The approved change to Phase 2 retains [expiring App user tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/generating-a-user-access-token-for-a-github-app) and [refresh tokens](https://docs.github.com/en/apps/creating-github-apps/authenticating-with-a-github-app/refreshing-user-access-tokens). Migration ab739c84d126 stores one AES-GCM encrypted pair per integration. Associated data binds client, user, integration, GitHub account, installation, generation and expiries. Keep the independent 32-byte base64 key stable across API and workers in backend secret storage. Loss or replacement requires reconnection. Without that key, Phase 2 connections cannot execute. No automatic conversion of old connections. Row locks serialize refresh within 90 seconds of expiry or following an authentication failure. A failed rotation may require reconnecting. Disconnect deletes the local grant. Revoke the App at GitHub separately for provider-wide revocation.

## Runtime and scope

The JWT owner scopes discovery at GET /integrations/github/tools. The planner receives only request-specific schemas and descriptions, with no per-user embedding model. The worker joins the claimed step and workflow to obtain its owner. The gateway checks the active grant, GitHub user identity, installation App and suspension, effective repositories and permissions. Phase 3 resolves dependency data. The gateway validates the final arguments again against the narrowed discovered schema and repository set, and checks the persisted generation before and after MCP execution. The provider enforces remaining user permissions. A request already sent cannot be recalled. Remote authorization is rechecked on subsequent operations.

| Names under github:: | Required repository read permission |
|---|---|
| list_authorized_repositories | Metadata. Local adapter over the authenticated installation repositories API, without broad repository search |
| get_file_contents, list_commits, get_commit | Contents |
| list_issues, issue_read with method get | Issues |
| list_pull_requests | Pull requests |

Only supported tools returned by discovery are exposed. Mutations are excluded at discovery and execution. JSON returned as a single text block can be used as structuredContent, with arrays wrapped under items. The existing runtime stores results in workflow history, including file contents. Use non-sensitive files. Secret-pattern filtering cannot identify arbitrary secrets.

Each process retains up to 16 sessions, one per active owner, with a 120-second idle cutoff. The fixed endpoint, integration, installation, generation, permissions and repository set determine reuse. Striped locks serialize same-owner initialization and calls. Disconnect closes local sessions. Other processes recheck the database even on cache hits. Shutdown and cancellation release resources. Extra REST round trips and paginated repository checks trade latency and rate budget for current authorization. Rate-limit delays extend existing retry backoff. Permanent failures use existing dead letters. Render or ENVIRONMENT=production disables shared stdio resources. Keep development resources on loopback. No deployment changes.

## Developer verification

1. In GitHub Settings → Developer settings → GitHub Apps → your **development** App → Permissions & events, set Contents, Issues and Pull requests to Read-only. Metadata is read-only. Remove unneeded write permissions. Save. Keep expiring user tokens enabled. In the installation owner's Settings → Applications → Installed GitHub Apps → Configure, review and accept the pending permission request as an installation admin. Select only a disposable repository with a small harmless README.md and a commit. Organization owners may need to approve via the notification email.
2. Use the Phase 2 local setup with callback http://localhost:8000/integrations/github/callback, setup http://localhost:8000/integrations/github/setup and dashboard http://localhost:3000/dashboard.html. Keep the development App ID, slug, client ID, client secret, GITHUB_APP_PRIVATE_KEY (PEM contents), SYNAPSE_GITHUB_TOKEN_KEY, Gemini and Supabase configuration local. Never put backend secrets in UI files. Configure the two keys yourself before starting. Use the same backend key on restarts.
3. In PowerShell at the project root with a dedicated, already running local PostgreSQL database called synapse_test and local PostgreSQL authentication configured, run the following. Adjust the port and role for that local cluster. The explicit environment variable overrides any hosted database setting.

~~~powershell
$env:DATABASE_URL = 'postgresql://synapse@127.0.0.1:55983/synapse_test'
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
$env:ALLOWED_ORIGINS = 'http://localhost:3000'
uv sync --locked
if ($LASTEXITCODE) { throw 'Dependency sync failed' }
uv run --locked alembic upgrade head
if ($LASTEXITCODE) { throw 'Local migration failed' }
uv run --locked alembic check
if ($LASTEXITCODE) { throw 'Schema check failed' }
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-access-log
~~~

The disposable automated test clusters are stopped after checks. Use your own local cluster for the above. In a second terminal at the same project root run

~~~powershell
python -m http.server 3000 --bind 127.0.0.1 --directory ui
~~~

4. Keep both terminals open. Check http://localhost:8000/health and open http://localhost:3000/landing.html in a regular browser. Sign in via Supabase. Disconnect any previous GitHub connection, then Connect GitHub and complete the browser flow. In browser Network inspect only the JSON responses of /integrations/github/status and /integrations/github/tools. Expect active and a namespaced catalog with input and available output schemas. Avoid copying headers or authorization URLs.
5. Confirm github::get_file_contents is available. Submit “Use GitHub get_file_contents to read README.md from OWNER/REPO.” Verify the named tool, arguments and expected harmless file content in the completed step or GET /workflows/{id}. A successful connection alone is insufficient.
6. With exactly one selected repository, submit “First call github::list_authorized_repositories as step repos. Then call github::get_file_contents for README.md, depending on repos. Use $ref paths [\"structuredContent\",\"repositories\",0,\"owner\"] and [\"structuredContent\",\"repositories\",0,\"repo\"] from repos for owner and repo.” Verify both references were persisted and the second step read the file. For two remote calls, inspect github::list_commits with perPage 1 first. If the result contains structuredContent.items[0].sha, ask for github::get_commit using that exact path as a dependency. Otherwise use the actual observed SHA path. Do not count literal substitution as propagation.
7. Try an unselected repository and a mutation request. Expect rejection without a write. Disconnect, refresh the dashboard, confirm discovery rejects access and repeat the read. Historical results remain. Verify any queued GitHub step fails on its next execution.
8. For optional multi-account verification use separate browser profiles and different SYNAPSE and GitHub accounts. Repeat with separate installations, then with one shared installation where the accounts have different private repository access. Run simultaneous reads and try exchanging repository names and workflow IDs. Expect only each user's permitted results, inaccessible foreign workflows and no effect on the second account after the first disconnects. Remove a repository permission and repeat with a warm session.

## Verification record

Combined offline suite on a disposable loopback PostgreSQL cluster with synthetic authentication and mocked providers passed 281 tests in 218.26 seconds (256 existing and 25 new). The live Gemini test module was excluded. The isolated source copy used the tracked MCP configuration and excluded local environment files. Ruff passed. Standard MyPy reported no issues across 65 files. Node checked dashboard syntax. Alembic upgraded to ab739c84d126 and reported no new operations. The test cluster was stopped.

The API schedules a wake-up for delayed retries while running. After process shutdown the database still holds pending work. If needed, use the same local environment as the API and run `uv run --locked python -m packages.runtime --burst --timeout 180` after the retry is due. This processes eligible workflows in that local database.

Live GitHub MCP, Supabase browser sign-in and live multi-account behavior remain unverified. Do not mark Phase 4 complete until those checks succeed.
