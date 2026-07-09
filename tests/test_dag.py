from packages.gateway_core.dag import WorkflowDAG
from packages.gateway_core.dag_models import ToolCallNode
from packages.gateway_core.dag_models import NodeStatus
import pytest

def test_add_node():
    dag = WorkflowDAG() #creates an empty graph
    node = ToolCallNode( #creates one node
        id = "s1",
        tool = "filesystem::read_file"
    )
    dag.add_node(node)#adds node tests the function created
    assert dag.get_node("s1") == node

def test_add_duplicate_nodes():
    dag = WorkflowDAG()
    node = ToolCallNode(
        id="s1",
        tool="filesystem::read_file"
    )
    dag.add_node(node)
    with pytest.raises(ValueError):
        dag.add_node(node)

    with pytest.raises(ValueError):
        dag.get_node("s2")

def test_add_edge():
    dag = WorkflowDAG()
    node1 = ToolCallNode(
        id = "s1",
        tool = "filesystem::read_file"
    )
    node2 = ToolCallNode(
        id = "s2",
        tool="filesystem:;write_file"
    )
    dag.add_node(node1)
    dag.add_node(node2)
    dag.add_edges("s1" , "s2")
    assert node2.depends_on ==["s1"]

    with pytest.raises(ValueError):
        dag.add_edges("s1" , "s3")

def test_add_duplicate_edge():
    dag = WorkflowDAG()
    node1 = ToolCallNode(
        id="s1",
        tool="filesystem::read_file"
    )
    node2 = ToolCallNode(
        id="s2",
        tool="filesystem::write_file"
    )

    dag.add_node(node1)
    dag.add_node(node2)

    dag.add_edges("s1", "s2")
    dag.add_edges("s1", "s2")

    assert node2.depends_on == ["s1"]

def test_build_indegree():
    dag = WorkflowDAG()

    node1 = ToolCallNode(
        id="s1",
        tool="tool1"
    )

    node2 = ToolCallNode(
        id="s2",
        tool="tool2",
        depends_on=["s1"]
    )

    node3 = ToolCallNode(
        id="s3",
        tool="tool3",
        depends_on=["s1"]
    )

    dag.add_node(node1)
    dag.add_node(node2)
    dag.add_node(node3)

    indegree = dag.build_indegree()

    assert indegree == {
        "s1": 0,
        "s2": 1,
        "s3": 1,
    }

def test_topological_sort():
    dag = WorkflowDAG()

    dag.add_node(ToolCallNode(
        id="s1",
        tool="tool1"
    ))

    dag.add_node(ToolCallNode(
        id="s2",
        tool="tool2",
        depends_on=["s1"]
    ))

    dag.add_node(ToolCallNode(
        id="s3",
        tool="tool3",
        depends_on=["s2"]
    ))

    order = dag.topological_sort()

    assert order == ["s1", "s2", "s3"]

def test_topological_sort_cycle():
    dag = WorkflowDAG()

    dag.add_node(
        ToolCallNode(
            id="s1",
            tool="tool1",
            depends_on=["s2"]
        )
    )

    dag.add_node(
        ToolCallNode(
            id="s2",
            tool="tool2",
            depends_on=["s1"]
        )
    )

    with pytest.raises(ValueError):
        dag.topological_sort()

def test_get_executable_nodes_no_dependencies():
    dag = WorkflowDAG()
    node = ToolCallNode(
        id="s1",
        tool="tool1"
    )

    dag.add_node(node)
    executable = dag.get_executable_nodes()
    assert executable == [node]

def test_get_executable_nodes_waits_for_dependencies():
    dag = WorkflowDAG()
    node1 = ToolCallNode(
        id="s1",
        tool="tool1"
    )
    node2 = ToolCallNode(
        id="s2",
        tool="tool2",
        depends_on=["s1"]
    )

    dag.add_node(node1)
    dag.add_node(node2)
    executable = dag.get_executable_nodes()
    assert executable == [node1]

def test_get_executable_nodes_after_dependency_completed():
    dag = WorkflowDAG()
    node1 = ToolCallNode(
        id="s1",
        tool="tool1"
    )
    node2 = ToolCallNode(
        id="s2",
        tool="tool2",
        depends_on=["s1"]
    )

    dag.add_node(node1)
    dag.add_node(node2)
    node1.status = NodeStatus.SUCCEEDED
    executable = dag.get_executable_nodes()
    assert executable == [node2]

def test_dag_to_json():
    dag = WorkflowDAG()
    dag.add_node(
        ToolCallNode(
            id = "s1",
            tool = "tool1"
        )
    )
    data = dag.dag_to_json()

    assert len(data["nodes"]) == 1
    assert data["nodes"][0]["id"] == "s1"
    assert data["nodes"][0]["tool"] == "tool1"

def test_dag_from_json():
    data = {
        "nodes": [
            {
                "id": "s1",
                "tool": "tool1",
                "args": {},
                "depends_on": [],
                "status": "pending"
            }
        ]
    }
    dag = WorkflowDAG.dag_from_json(data)
    node = dag.get_node("s1")

    assert node.id == "s1"
    assert node.tool == "tool1"

def test_dag_serialization_roundtrip():
    dag = WorkflowDAG()
    dag.add_node(
        ToolCallNode(
            id="s1",
            tool="tool1"
        )
    )
    dag.add_node(
        ToolCallNode(
            id="s2",
            tool="tool2",
            depends_on=["s1"]
        )
    )

    data = dag.dag_to_json()
    restored = WorkflowDAG.dag_from_json(data)
    assert restored.dag_to_json() == data