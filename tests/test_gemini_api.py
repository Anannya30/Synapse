from packages.gateway_core.llm import LLMClient
from packages.gateway_core.planner import Planner
from packages.gateway_core.planner_models import WorkflowPlan
from dotenv import load_dotenv
from google import genai
import os
load_dotenv()


sample_tool = {
    "name": "filesystem::read_file",
    "description": "Reads a text file.",
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "encoding": {"type": "string"},
        },
        "required": ["path"],
    },
}

def test_gemini_api_key_exists():
    api_key = os.getenv("GEMINI_API_KEY")

    assert api_key is not None
    assert api_key != ""

def test_gemini_connection():

    client = genai.Client(
        api_key=os.getenv("GEMINI_API_KEY")
    )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents="Reply with exactly one word: Connected",
    )

    assert response.text is not None

def test_gemini_returns_connected():

    client = genai.Client(
        api_key=os.getenv("GEMINI_API_KEY")
    )

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents="Reply with exactly one word: Connected",
    )

    assert "connected" in response.text.lower()

def test_generate_plan():
    llm = LLMClient()
    planner = Planner(llm)

    plan = planner.generate_plan(
        task = "return exactly one workflow step that reads notes.txt",
        tools = [sample_tool],
    )

    assert isinstance(plan , WorkflowPlan)
    assert len(plan.steps) >=1
    assert plan.steps[0].tool == "filesystem::read_file"