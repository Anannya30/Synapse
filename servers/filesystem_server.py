import os
from pathlib import Path as SyncPath
import anyio
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("filesystem")

# All reads/writes are confined to this directory.
BASE_DIR = SyncPath(os.getenv("FILESYSTEM_BASE_DIR", "workspace")).resolve()
BASE_DIR.mkdir(parents=True, exist_ok=True)


def _safe_path(path: str) -> SyncPath:
    target = (BASE_DIR / path).resolve()
    if not target.is_relative_to(BASE_DIR):
        raise ValueError(f"Path outside workspace is not allowed: {path}")
    return target


@mcp.tool()
async def read_file(path: str) -> str:
    return await anyio.Path(_safe_path(path)).read_text()


@mcp.tool()
async def write_file(path: str, content: str) -> str:
    target = _safe_path(path)
    await anyio.Path(target.parent).mkdir(parents=True, exist_ok=True)
    await anyio.Path(target).write_bytes(content.encode("utf-8"))
    return f"Wrote {path}"


if __name__ == "__main__":
    mcp.run()