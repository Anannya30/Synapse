#server registry centralized system for managing and instantiating MCP servers
#loads and manages instances of MPServeronfig from a yaml file 
#pyyaml -- loads and parses yaml files 
import os
import yaml
from pathlib import Path
from .models import MCPServerConfig

class ServerRegistry:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.servers: dict[str, MCPServerConfig] = {}

    def load(self) -> None: #reads YAML file creats MPServerconfig objects
        raw = yaml.safe_load(self.path.read_text())

        for name, cfg in raw["servers"].items():
            cfg["name"] = name
            self.servers[name] = MCPServerConfig(**cfg)

    def load_shared(self) -> None:
        """Never expose the development GitHub PAT to shared workflows."""
        self.load()
        if os.getenv("RENDER") or os.getenv("ENVIRONMENT","").lower() in {"production","prod"}:
            self.servers.clear()
            return
        for name, server in list(self.servers.items()):
            if name.lower() == "github" or "GITHUB_PERSONAL_ACCESS_TOKEN" in (server.env or []):
                del self.servers[name]

    def get(self, name: str) -> MCPServerConfig: #retrives a registred server by name
        if name not in self.servers:
            raise KeyError(f"MCP server '{name}' not found in registry")
        return self.servers[name]
    
    def list_servers(self) -> list[str]: #returns a list of all the servers available in YAML
        return list(self.servers.keys())