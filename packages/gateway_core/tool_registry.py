#manages all the info abt tools and which server they belong to stores in the format server :: tool_name
#tool

from .tool_indexer import ToolIndexer
class ToolRegistry:
    def __init__(self):
        self.tools = {}
        self.indexer = ToolIndexer()
    
    def register_tools(self , server_name: str , tools):
        for tool in tools:
            full_name = f"{server_name}::{tool.name}"
            self.tools[full_name] = tool
            self.indexer.index_tool(
                full_tool_name = full_name,
                description=tool.description,
                input_schema=tool.inputSchema
            )
    
    def list_tools(self):
        return list(self.tools.keys())
    
    def export_catalog(self , tool_names = None):
        catalog = []

        if tool_names is None:
            tool_names = self.tools.keys()

        for full_name in tool_names:
            tool = self.tools[full_name]
            catalog.append(
                {
                    "name" : full_name,
                    "description" : tool.description,
                    "input_schema" : tool.inputSchema,
                }
            )
        return catalog
        