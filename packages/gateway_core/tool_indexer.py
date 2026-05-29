#indexes tools whenever they are registred -- helps in searching what tool is required when a query is sent by client 
# eg push to github and notify slack -- tools required github :: commit() and slack :: send_message() .. with the help of description we can do semantic searching and retrieve the required tools 

class ToolIndexer:
    def __init__(self):
        self.documents = {}

    def index_tool(self , full_tool_name : str , description : str , input_schema : dict):
        document = {
            "name" : full_tool_name,
            "description" : description,
            "input_schema" : input_schema,
        }

        self.documents[full_tool_name]= document

    def get_all_documents(self):
        return list(self.documents.values())