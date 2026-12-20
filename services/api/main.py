from dotenv import load_dotenv
load_dotenv(override=False)
from fastapi import FastAPI, Depends , HTTPException
from contextlib import asynccontextmanager
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from google.genai import errors as genai_errors
from services.api.auth import require_user
from packages.gateway_core.github_tools import configured_tools
from packages.runtime.context_resolver import check_data
from packages.gateway_core.references import ReferenceErrorCode
from services.api import github
from services.api.github import ProtectCallbacks, router as github_router
from services.api.integrations import router as integrations_router
from fastapi.middleware.cors import CORSMiddleware
import os
from packages.gateway_core.gateway import MCPGateway
from packages.gateway_core.planner import Planner
from packages.gateway_core.registry import ServerRegistry
from packages.gateway_core.validator import PlanValidator , PlanningError
from packages.runtime.bridge import plan_to_workflow
from packages.runtime.database import get_session
from packages.runtime.repository import WorkflowRepository
from services.api.approvals import router as approvals_router
from services.api.worker_runner import ensure_running, shutdown,recover_approvals
import asyncio
from starlette.concurrency import run_in_threadpool
from uuid import UUID
import logging

logger = logging.getLogger(__name__)

async def build_catalog(registry:ServerRegistry , gateway:MCPGateway) ->list[dict]:
    catalog = []
    for server in registry.list_servers():
        try:
            result = await gateway.list_tools(server)
        except Exception:
            logger.exception(
                "MCP server '%s' failed to start , skipping it's tools" , server
            )
            continue
        tools = getattr(result, "tools", result) 
        for tool in tools:
            catalog.append(
                {
                    "name" : f"{server}::{tool.name}",
                    "description": tool.description,
                    "input_schema": tool.inputSchema,
                    "output_schema": getattr(tool, "outputSchema", None),
                }
            )
    logger.info("tool catalog builf: %d tools from %d servers", len(catalog) , len(registry.servers))
    return catalog

@asynccontextmanager
async def lifespan(app: FastAPI):#code which should run once at startup and once at shutdown
    registry = ServerRegistry(os.getenv("MCP_SERVERS_PATH", "config/mcp-servers.yaml"))
    registry.load_shared()
    gateway = MCPGateway(registry,configured_tools(github.configured()))

    app.state.gateway = gateway
    recovery=asyncio.create_task(recover_approvals(gateway)) if gateway.github else None
    try:
        app.state.catalog = await build_catalog(registry , gateway)
        app.state.planner = Planner()
        app.state.validator = PlanValidator()

        yield#everything above yeild runs at startup and after that runs at shutdown basically yield -- pause here and let server handle requests as long as it is alive
    finally:
        if recovery:
            recovery.cancel()
            await asyncio.gather(recovery,return_exceptions=True)
        await shutdown()
        if gateway.github:
            await gateway.github.sessions.close()
        for server_name , manager in gateway.sessions.items():
            try:
                await manager.close()
            except Exception:
                logger.warning("MCP server '%s' did not shut down cleanly" , server_name)

app = FastAPI(lifespan=lifespan)
app.include_router(github_router)
app.include_router(approvals_router)
app.include_router(integrations_router)
ALLOWED_ORIGINS= [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS" , "http://localhost:3000").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST" , "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.add_middleware(ProtectCallbacks)

@app.get("/health")
async def health() -> dict:
    tool_count = len(getattr(app.state, "catalog", []))
    if tool_count == 0 and not getattr(getattr(app.state,"gateway",None),"github",None):
        raise HTTPException(
            status_code=503,
            detail="No MCP tools available; the gateway cannot execute any workflow",
        )
    return {
        "status" : "ok",
        "tools": tool_count,
    }


class CreateWorkflowRequest(BaseModel):
    task : str

@app.post("/workflows")
async def create_workflow(body: CreateWorkflowRequest, session: AsyncSession = Depends(get_session) , user_id: str = Depends(require_user)) -> dict:
    try:
        check_data(body.task)
    except ReferenceErrorCode:
        raise HTTPException(422,"Remove credentials from your request.") from None
    catalog = list(app.state.catalog)
    gateway=getattr(app.state,"gateway",None)
    explicit="github" in body.task.lower()
    if getattr(gateway,"github",None) or explicit:
        try:
            catalog.extend(await github.discover(gateway,user_id))
        except HTTPException:
            if explicit or not catalog:
                raise
    try:
        plan = await run_in_threadpool(app.state.planner.generate_valid_plan , body.task , catalog , app.state.validator)
        check_data(plan.model_dump())
    except ReferenceErrorCode:
        raise HTTPException(422,"Workflow contains unsafe data.") from None
    except PlanningError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except genai_errors.ClientError as e:
        if e.code == 429:
            raise HTTPException(
                status_code=429,
                detail="The planning service is temporarily rate-limited. Please try again in a minute.",
            )
        raise HTTPException(
            status_code=502,
            detail="The planning service returned an error. Please try again later.",
        )
    except genai_errors.ServerError:
        logger.warning("Gemini server error")
        raise HTTPException(
            status_code=503,
            detail="The planning model is temporarily overloaded. Please try again in a moment.",
        )
    except ValueError:
        logger.warning("Planner produced no usable output")
        raise HTTPException(
            status_code=502,
            detail="The planner returned no usable output.",
        )

    repository = WorkflowRepository(session)
    workflow_id = await plan_to_workflow(plan, repository , user_id , body.task)
    ensure_running(app.state.gateway)

    return {"workflow_id": str(workflow_id), "status": "PENDING"}

@app.get("/workflows")
async def list_workflows(
    session: AsyncSession = Depends(get_session),
    user_id: str = Depends(require_user),
) -> list[dict]:
    repository = WorkflowRepository(session)
    workflows = await repository.list_workflows(user_id)

    return [
        {
            "workflow_id": str(w.id),
            "status": w.status,
            "task": w.task,
            "created_at": w.created_at.isoformat(),
        }
        for w in workflows
    ]

def _parse_workflow_id(workflow_id: str) -> UUID:
    try:
        return UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="workflow is not found")

@app.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id : str,session: AsyncSession = Depends(get_session) , user_id: str = Depends(require_user))->dict :
    repository = WorkflowRepository(session)
    workflow , steps = await repository.get_workflow_with_steps(_parse_workflow_id(workflow_id) , user_id)

    if workflow is None:
        raise HTTPException(status_code=404 , detail="workflow is not found")
    return {
        "status" : workflow.status,
        "steps":[
            {
                "step_id": step.step_id,
                "status": step.status,
                "tool_name": step.tool_name,
                "tool_args": step.tool_args,
                "error": step.error,
                "output": step.output, 
            }
            for step in steps
        ]
    }

@app.get("/workflows/{workflow_id}/events")
async def get_workflow_events(workflow_id : str , session : AsyncSession = Depends(get_session), user_id: str = Depends(require_user))->list[dict]:
    repository = WorkflowRepository(session)
    events = await repository.get_events(_parse_workflow_id(workflow_id) , user_id)
    if events is None:
        raise HTTPException(status_code=404, detail="workflow not found")

    # Reconstruct the original success payload from the canonical step output.
    sources = {
        event.step_id for event in events
        if event.event_type == "STEP_SUCCEEDED" and event.step_id and "output" not in event.payload
    }
    outputs = await repository.successful_outputs(_parse_workflow_id(workflow_id), user_id, sources)
    return [
        {
            "event_type": event.event_type,
            "step_id": event.step_id,
            "payload": (
                {"output": outputs[event.step_id]}
                if event.event_type == "STEP_SUCCEEDED" and event.step_id in outputs
                else event.payload
            ),
            "created_at": event.created_at.isoformat(),
        }
        for event in events
    ]