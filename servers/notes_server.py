from mcp.server.fastmcp import FastMCP

mcp = FastMCP("notes")

notes: list[str] = []

@mcp.tool()
def add_note(note: str) -> str:
    notes.append(note)
    return f"Note added: '{note}'"

@mcp.tool()
def list_notes() -> list[str]:
    return notes if notes else ["No notes yet."]

if __name__ == "__main__":
    mcp.run()