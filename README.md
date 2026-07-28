# SYNAPSE

You type a task in plain English. An LLM figures out which tools to call and in what order. A worker actually calls them.

That's it, that's the project.

Under the hood it's a workflow orchestration runtime sitting on top of MCP (Model Context Protocol). Gemini generates a structured plan of tool calls with dependencies, the plan gets validated (do these tools exist, do the dependencies resolve, are there cycles), converted into a DAG, and persisted. A worker then claims whatever steps are ready, executes each one against an MCP server over a stdio subprocess, and records what happened — with retries, exponential backoff, and a dead-letter queue for the ones that never work out.

Built mostly to understand how agent orchestration actually works when you don't hand the whole thing to a framework.

## Live Demo

**App:** https://synapse-rho-ten.vercel.app

**API:** https://synapse-api-p4qp.onrender.com/health

Heads up: the backend is on Render's free tier, which spins down when nobody's using it. The first request after a quiet period takes ~50 seconds to wake it up. It looks frozen. It isn't. (Probably.)

Also the Gemini free tier has a daily request cap, so if planning starts 429-ing, that's why.

## How it actually works

```
plain-English task (from the dashboard, with a Supabase JWT)
  |
  v  POST /workflows
Planner.generate_valid_plan()  --  Gemini call, one repair attempt if the plan is invalid
  |     PlanningError -> 422 | quota -> 429 | model overloaded -> 503
  v
plan_to_workflow()  --  build the DAG, insert workflow + N steps
  |
  v  worker wakes up (it lives inside the API process)
claim_ready_steps()  --  SELECT ... FOR UPDATE SKIP LOCKED
  |
  v
StepExecutor  --  validate args against the tool's JSON schema, then call it
  |               MCPGateway -> MCPSessionManager -> stdio subprocess
  v
mark success / failure, append events, retry with backoff or dead-letter
  |
  v
dashboard polls every 2.5s and animates the step chain
```

The worker is in-process and adaptive: the API wakes it when a workflow is created, it polls every ~3s while there's work, and it stops after a couple of idle passes. This is entirely so Neon can scale to zero instead of being kept awake 24/7 by a polling loop that has nothing to do. There's also a GitHub Actions cron as a backstop, for workflows that got stranded when the free instance went to sleep mid-run.

## Features

* plain-English task → validated, executable workflow plan
* dependency-aware DAG execution (steps wait for what they depend on)
* argument validation against each tool's schema before the call is made — bad args fail permanently instead of retrying three times
* retries with exponential backoff, plus a dead-letter queue
* per-user ownership on every workflow (you can't read someone else's runs)
* Supabase auth, ES256 JWTs verified against the JWKS endpoint
* live event log + animated step chain in the dashboard
* run history, backed by the API rather than localStorage
* new MCP servers are added by editing a YAML file, no code changes
* the planner refuses impossible tasks instead of inventing a plausible-looking plan with the wrong tool

## Tech Stack

**Backend**

* FastAPI + uvicorn
* SQLAlchemy 2 (async) + asyncpg
* Alembic for migrations
* google-genai (Gemini)
* MCP Python SDK
* uv for dependency management

**Frontend**

* static HTML / CSS / JS, no build step, no framework
* Supabase JS via CDN

**Database**

* Neon Postgres

**Deployment**

* Vercel (frontend)
* Render (API + in-process worker)
* GitHub Actions (cron worker as a fallback)

## Project Structure

```
services/api/
  main.py            FastAPI app, lifespan, routes
  auth.py            Supabase JWT verification
  worker_runner.py   the in-process adaptive worker loop

packages/
  gateway_core/
    registry.py        loads mcp-servers.yaml
    session_manager.py stdio sessions, reconnects dead ones
    gateway.py         tool catalog + schema cache
    planner.py         Gemini planning with one repair attempt
    validator.py       does this plan actually make sense
    dag.py             plan -> DAG
  runtime/
    models.py        Workflow, WorkflowStep, Event, DeadLetter
    repository.py    all the queries
    executor.py      calls one tool, classifies what went wrong
    worker.py        claim, execute, retry, complete
    bridge.py        plan -> database rows

servers/            demo MCP servers (notes, filesystem)
config/             which MCP servers exist
ui/                 the whole frontend
alembic/            migrations
```

## Running Locally

```bash
git clone https://github.com/Anannya30/Synapse.git
cd Synapse
uv sync
```

Copy `.env.example` to `.env` and fill it in. Copy `config/mcp-servers.prod.yaml` to `config/mcp-servers.yaml` and add whatever servers you want locally.

Apply migrations:

```bash
alembic upgrade head
```

Run the API:

```bash
uv run uvicorn services.api.main:app --reload
```

Run the UI in a second terminal (serve it over http, `file://` breaks CORS):

```bash
python -m http.server 3000 --directory ui
```

Then open http://localhost:3000. The worker starts itself when you submit a task — no separate worker command needed.

### Environment variables

```
DATABASE_URL          Neon connection string
GEMINI_API_KEY
GEMINI_MODEL          any model you choose 
SUPABASE_URL          used to build the JWKS URL
MCP_SERVERS_PATH      which server config to load
ALLOWED_ORIGINS       comma-separated CORS origins
FILESYSTEM_BASE_DIR   sandbox root for the filesystem server
```

## MCP Servers

The registry (`config/mcp-servers.yaml`) drives everything. Adding a stdio server is a YAML entry:

```yaml
servers:
  notes:
    transport: stdio
    command: python
    args: [servers/notes_server.py]
```

Tools get namespaced as `server::tool` in the catalog Gemini sees.

There's also a GitHub MCP server that runs through Docker locally — 44 tools, and `github::get_me` works end to end through the dashboard. It's **not** in the deployed config, because Render's containers can't run Docker. The deployed instance has 4 tools: notes and filesystem.

Note that if a server fails to start, the app logs it and skips that server rather than refusing to boot. One broken subprocess shouldn't take down the whole API.

## Possible Improvements(yes i'll definitely get back to them)

* context passing between steps (`{{steps.X.output}}` templating)
* proper multi-tenancy — per-user OAuth, encrypted token storage, per-user tool sessions
* more MCP servers (Slack, Jira, Gmail)