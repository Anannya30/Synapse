from packages.gateway_core.dag import WorkflowDAG
from packages.gateway_core.dag_models import ToolCallNode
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