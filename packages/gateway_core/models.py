#MPServeronfig class in pydantic model defines the schema for the mcp server 
# ensures -- type saftey and validaion for server configuration data
#pydantic validates this structure whenever config is loaded 

from pydantic import BaseModel
from typing import Literal


class MCPServerConfig(BaseModel):
    name: str
    transport: Literal["stdio", "http", "websocket"]

    command: str | None = None
    args: list[str] = []
    env: list[str] = []    

    url: str | None = None

    max_connections: int = 1
    health_check_interval: int = 30