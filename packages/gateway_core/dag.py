from collections import deque
from .dag_models import DAGNode, NodeStatus, ToolCallNode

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
    
    def build_indegree(self) -> dict[str , int]:#counts indegree for all the nodes
        indegree = {}

        for node_id in self.nodes: #initialize indegree for all nodes to zero
            indegree[node_id] = 0

        for node in self.nodes.values():
            for dependency in node.depends_on:
                indegree[node.id] += 1

        return indegree
    
    def topological_sort(self) -> list[str]:
        indegree = self.build_indegree()
        queue: deque[str] = deque()
        order = []

        for node_id , degree in indegree.items():
            if degree == 0: #if indegree is zero it does not depend on any output hence can be executed and add to the queue output , find all the nodes with indegree zero
                queue.append(node_id)

        while queue:
            current = queue.popleft()#remove the next executable node
            order.append(current)

            for node in self.nodes.values():
                if current in node.depends_on: #reduce the indegree for the nodes which depend on the node with zero indegrees as it executes
                    indegree[node.id] -=1

                    if indegree[node.id] == 0:#if indegree becomes zero add it to the result
                        queue.append(node.id)

        if len(order) != len(self.nodes):
            raise ValueError("Workflow contains a cycle")

        return order
    
    def get_executable_nodes(self) -> list[DAGNode]:
        executable_nodes = []

        for node in self.nodes.values():
            if node.status != NodeStatus.PENDING:
                continue

            ready = True
            for dependency_id in node.depends_on:
                dependency = self.get_node(dependency_id)
                if dependency.status != NodeStatus.SUCCEEDED:
                    ready = False
                    break

            if ready:
                executable_nodes.append(node)

        return executable_nodes
    
    def dag_to_json(self) -> dict:
        return {
            "nodes": [
                node.model_dump() for node in self.nodes.values()
            ]
        }

    @classmethod
    def dag_from_json(cls , data:dict) -> "WorkflowDAG":
        dag = cls()

        for node_data in data["nodes"]:
            node = ToolCallNode.model_validate(node_data)
            dag.add_node(node)

        return dag