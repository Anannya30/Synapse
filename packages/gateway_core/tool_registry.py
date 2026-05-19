#manages all the info abt tools and which server they belong to stores in the format server :: tool_name

class ToolRegistry:
    def __init__(self):
        self.tools = {}
    
    def registry_tools(self , server_name: str , tools):
        for tool in tools:
            full_name = f"{server_name}::{tool.name}"
            self.tools[full_name] = tool
    
    def list_tools(self):
        return list(self.tools.keys())