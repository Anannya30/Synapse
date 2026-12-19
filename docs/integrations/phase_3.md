# Phase 3 - Dynamic context propagation

## Run a single local check

From the repository root, use the existing Phase 1 isolated PostgreSQL
cluster. If the cluster has been removed, follow the
[local database setup](phase_1.md#local-powershell-runbook) through the
migration step first. Never use a hosted application database for these tests.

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
if ($LASTEXITCODE) { throw 'Check the isolated cluster' }
$actual = psql -X -w -h 127.0.0.1 -p 55983 -U synapse -d synapse_test -Atc 'SHOW data_directory'
if ($LASTEXITCODE -or [IO.Path]::GetFullPath($actual) -ne "$d\data") {
    throw 'Unexpected PostgreSQL target'
}
$env:SYNAPSE_TEST_DATABASE_URL = 'postgresql://synapse@127.0.0.1:55983/synapse_test'
$env:DATABASE_URL = $env:SYNAPSE_TEST_DATABASE_URL
$env:MCP_SERVERS_PATH = 'config/mcp-servers.prod.yaml'
uv run --locked pytest tests/test_context.py::test_filesystem_to_notes -q
```

Expect one pass. This offline check substitutes a controlled LLM response
and runs the planner, validator, bridge, worker, real MCP servers and
PostgreSQL. The file is created **after** planning. A fresh worker and
database session process each round. The test verifies the exact original
text in the resulting note list and removes its workflow rows.

For an optional live dashboard check, use the same configured terminal
with the local Gemini and Supabase settings. Restart the API after code changes.
Write a non-sensitive text file in the default workspace with a unique name.
For example, if this file does not exist yet:

```powershell
New-Item -ItemType Directory -Force workspace | Out-Null
New-Item -ItemType File workspace/phase3-demo.txt -Value 'Cedar sample 731'
uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

In another terminal from the repository root serve the UI with
`python -m http.server 3000 --bind 127.0.0.1 --directory ui` if needed.
Sign in at http://localhost:3000 and submit this prompt.

> Read phase3-demo.txt. Add a note containing the exact text returned by
> reading that file, then list notes. Use these three operations in order.

Confirm the workflow completes and the list contains the file text.
The model receives the task and tool descriptions during planning. The
worker resolves the data locally. Do not put secrets in the task or file.

## Wire format and example

```json
{
  "steps": [
    {
      "id": "read",
      "tool": "filesystem::read_file",
      "args": {"path": "phase3-demo.txt"},
      "depends_on": []
    },
    {
      "id": "save",
      "tool": "notes::add_note",
      "args": {
        "note": {"$ref": {"step_id": "read", "path": ["structuredContent", "result"]}}
      },
      "depends_on": ["read"]
    },
    {
      "id": "show",
      "tool": "notes::list_notes",
      "args": {},
      "depends_on": ["save"]
    }
  ]
}
```

A reference is an object whose sole key is `$ref`. Its value contains a
step_id and optional path. An absent or empty path selects the entire JSON
output. A root replacement must produce an object. Multiple references may
appear at any nested argument position alongside constants. Strings select
object fields. Zero-based integers select list items. For example,
`["content",0,"text"]` selects the first text block from a compatible result.
Numbers never become string keys. Null, false, zero and empty strings remain
valid distinct values. Text containing expressions stays literal. Objects
returned by a tool are never parsed as another round of references.

The API catalog includes MCP outputSchema when available. That schema
describes structuredContent inside the persisted CallToolResult. The prompt
shows exact output paths for advertised fields. Tools without output schemas
still use runtime validation. The sample notes server returns a confirmation
and supports listing notes. It has no read-by-ID tool. Its notes live in
the process and may be shared across users. The list operation is an ordering
dependency, while the save operation consumes a real runtime reference.

## Planning and execution

1. PlanStep validates the strict shape and bounds of references.
   PlanValidator rejects duplicate IDs, unknown or self references, cycles,
   undeclared dependencies and references to later producers. Declare
   direct dependencies even if a producer is also a transitive ancestor.
   Invalid plans receive the existing single repair attempt. A known
   structured output must be addressed through its MCP result envelope.
2. The bridge persists the template in the plan, DAG and tool_args.
   SQL row locking and SKIP LOCKED claims are unchanged. Branches run in
   separate sessions with asyncio.gather. Fresh status columns prevent a
   long-lived ORM identity map from hiding commits by other workers.
3. The worker reads the owner from the claimed step's parent workflow.
   The repository checks stored edges and loads all requested outputs in
   one query constrained by workflow ID, owner, source IDs, SUCCEEDED and
   SQL non-null output. JSON null remains selectable. Static steps skip
   the dependency query.
4. context_resolver.py builds fresh arguments, traversing only planned
   references. It validates the resulting object against the actual input
   schema before the executor calls MCP. It never writes resolved arguments
   back to the template.
5. Success and output commit together before the scheduler releases
   dependents. Each retry reads persisted outputs again. Worker restarts
   do not need an in-memory context. Workflow.context remains untouched.
   No schema migration or second output store is required.

## Limits and failure semantics

| Limit | Reason |
| --- | --- |
| 100 characters per step ID | Matches workflow_steps.step_id |
| 128 references per step | Bounds repeated expansion and fan-in |
| 16 segments per path, 256 characters per key | Bounds traversal |
| Indices 0 through 2147483647 | Strict integer range, excluding booleans |
| 32 nesting levels | Bounds recursive template, output and resolved-data walks |
| 256 KiB compact UTF-8 JSON per dynamic argument object | Bounds downstream expansion |

Resolution errors use stable categories such as context.malformed_reference,
context.unavailable_output, context.undeclared_dependency, context.missing_field,
context.invalid_index, context.path_type, context.input_schema,
context.argument_type, context.invalid_json, context.reference_limit,
context.depth_limit, context.size_limit and context.sensitive_output.
These failures are permanent and go through STEP_FAILED and the existing
dead-letter path on the first attempt. A failed prerequisite prevents
dependent execution and produces a failed workflow. Transient MCP failures
continue through normal backoff and retry scheduling.

The worker stores tool output only on WorkflowStep. Persisted success
events identify the tool. The authenticated events endpoint joins the data
back by owner and workflow for the original output payload, and respects
historical event payloads. Resolution errors and dynamic tool failures do
not include argument values. The resolver cannot read environment variables,
GitHub token caches, arbitrary workflow context or other workflows.
The session manager uses the SDK's platform-safe environment plus
FILESYSTEM_BASE_DIR and explicitly configured variables. Treat server
configuration as privileged.

Common credential fields, bearer strings, private key markers and recognizable
token patterns are blocked. These checks can reject benign data and cannot
identify every secret embedded in free text. They are defense in depth.
The persisted output itself can be larger than the dynamic argument budget.
Only the selected data is forwarded. File access and in-memory notes retain
the existing server trust boundaries. This phase adds no per-user MCP sessions,
GitHub execution, approvals or deployment.

## Automated verification

Use `uv run --locked pytest tests/test_context.py -q` for all context checks
and `uv run --locked pytest tests/test_phase1.py tests/test_github.py -q`
for the prior integration suites. Follow the [Phase 2 offline regression
instructions](phase_2.md#automated-checks) for legacy tests, excluding
test_context.py as well. Run `uv run --locked mypy .`, the configured Ruff
hook and `uv run --locked alembic check` against the same local environment.
