import anyio
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("filesystem")


@mcp.tool()
async def read_file(path: str) -> str:
    """
    Reads a text file and returns its contents.
    """
    return await anyio.Path(path).read_text()


@mcp.tool()
async def write_file(path: str, content: str) -> str:
    """
    Writes text content to a file.
    """
    await anyio.Path(path).write_text(content)
    return "OK"


if __name__ == "__main__":
    mcp.run()