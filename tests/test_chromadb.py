import chromadb
from packages.gateway_core.tool_indexer import ToolIndexer

def test_chromadb_starts():
    client = chromadb.Client()

    collection = client.create_collection(
        name = "test_collection"
    )

    assert collection is not None

def test_tool_indexer_creates_collection():
    indexer = ToolIndexer()
    assert indexer.collection is not None

def test_tool_added_to_chroma():
    indexer = ToolIndexer()

    indexer.index_tool(
        full_tool_name="test::tool",
        description = "reads a file",
        input_schema={
            "properties" : {
                "path" :{
                    "type": "string"
                }
            }
        }
    )

    result = indexer.collection.get(
        ids = ["test::tool"]
    )

    assert len(result["ids"]) == 1