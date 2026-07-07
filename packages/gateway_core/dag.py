from .dag_models import DAGNode

class WorkflowDAG:
    def __init__(self):
        self.nodes:dict[str , DAGNode] = {}

    def add_node(self , node:DAGNode) -> None:
        if node.id in self.nodes:
            raise ValueError(f"Node '{node.id}' already exists")
        self.nodes[node.id] = node

    def get_node(self , node_id:str) -> DAGNode:
        if node_id not in self.nodes:
            raise ValueError(f"Node '{node_id}' does not exist")
        
        return self.nodes[node_id]
    
    def add_edges(self , from_node:str , to_node:str) -> None:
        if from_node not in self.nodes:
            raise ValueError(f"Node '{from_node}' does not exist")
        
        if to_node not in self.nodes:
            raise ValueError(f"Node '{to_node}' does not exist")
        
        destination = self.nodes[to_node]
        if from_node not in destination.depends_on:
            destination.depends_on.append(from_node)
        