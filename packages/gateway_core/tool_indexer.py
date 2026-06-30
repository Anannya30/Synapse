#indexes tools whenever they are registred -- helps in searching what tool is required when a query is sent by client 
# eg push to github and notify slack -- tools required github :: commit() and slack :: send_message() .. with the help of description we can do semantic searching and retrieve the required tools 
#connected to tool registry as related to tool lifecycle not session lifecycle

from .embeddings import generate_embedding
import numpy as np
import chromadb

class ToolIndexer:
    def __init__(self):
        self.documents = {}

        self.client = chromadb.Client()

        self.collection = self.client.get_or_create_collection(
            name = "tool_index"
        )

    def build_search_text(self , full_tool_name:str , description:str , input_schema:dict)->str: #stores normal schema in a semantic retireval friendly way 
        properties = input_schema.get("properties" , {})
        inputs = []

        for name , info in properties.items(): 
            field_type = info.get("type" , "unknown")

            inputs.append(f" - {name}({field_type})")
        inputs_text = ", ".join(inputs)
        search_text = (
            f"Tool: {full_tool_name}\n"
            f"Description: {description}\n"
            f"Inputs: {inputs_text}"
        )
        return search_text

    
    def index_tool(self , full_tool_name : str , description : str , input_schema : dict):
        search_text = self.build_search_text(full_tool_name, description, input_schema)
        embedding = generate_embedding(search_text)

        document = {
            "name" : full_tool_name,
            "description" : description,
            "input_schema" : input_schema,
            "search_text": search_text,
            "embedding": embedding, #currently storing it memory later will sift to chromaDB for storing vector embeddings
        }
        

        self.documents[full_tool_name]= document

        self.collection.add(
            ids = [full_tool_name],
            documents = [search_text],
            metadatas = [
                {
                    "tool_name" : full_tool_name
                }
            ],
            embeddings=[embedding],
        )

    def get_all_documents(self):
        return list(self.documents.values())
    
    def cosine_similarity(self , embedding1: list[float] , embedding2: list[float])->float:
        vec1 = np.array(embedding1)
        vec2 = np.array(embedding2)

        similarity = np.dot(vec1 , vec2) /(np.linalg.norm(vec1) * np.linalg.norm(vec2))

        return float(similarity)
    
    def search(self , query : str , top_k : int = 5):
        query_embedding = generate_embedding(query)
        results = []

        for document in self.documents.values():
            score = self.cosine_similarity(query_embedding , document["embedding"])

            results.append((score , document))

        results.sort(key = lambda x: x [0] , reverse = True)

        return results[:top_k]