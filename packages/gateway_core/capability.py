#info abt the capabilty of the LLM basically the available/ready servers and tool info
class CapabilitySnapshot:
    def __init__(self , servers , tools):
        self.servers = servers
        self.tools = tools 

    def to_dict(self):
        return {
            "servers" : self.servers,
            "tools" : self.tools
        }