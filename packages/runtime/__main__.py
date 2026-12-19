from packages.gateway_core.github_tools import configured_tools
from packages.runtime.github_client import GitHub
import argparse
import asyncio
import os
from packages.gateway_core.gateway import MCPGateway
from packages.gateway_core.registry import ServerRegistry
from packages.runtime.database import SessionLocal
from packages.runtime.repository import WorkflowRepository
from packages.runtime.executor import StepExecutor
from packages.runtime.worker import WorkflowWorker

async def run_burst(timeout_seconds:int):
    registry = ServerRegistry(
        os.getenv("MCP_SERVERS_PATH", "config/mcp-servers.yaml")
    )
    registry.load_shared()#loads server
    gateway = MCPGateway(registry,configured_tools(GitHub.configured()))#builds gateway

    async with SessionLocal() as session:#opening a db session
        repository = WorkflowRepository(session)#db access layer
        executor = StepExecutor(gateway)#tool calling layer
        worker = WorkflowWorker(repository , executor , session_factory=SessionLocal)

        try:
            await worker.burst_execute(timeout_seconds)
        finally:
            await gateway.close()

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--burst",
        action = "store_true",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=180,
    )
    args = parser.parse_args()
    if args.burst:
        asyncio.run(run_burst(args.timeout))

if __name__ == "__main__":
    main()

