from packages.gateway_core.planner_utils import build_planner_prompt
from packages.gateway_core.planner_models import WorkflowPlan
from packages.gateway_core.llm import LLMClient
import json


class Planner:
    def __init__(self, llm_client: LLMClient | None = None):
        if llm_client is None:
            self.llm_client = LLMClient()
        else:
            self.llm_client = llm_client

    def build_prompt(self, task: str, tools: list[dict]) -> str:  # coordinates the workflow planning process.
        return build_planner_prompt(task, tools)

    def generate_plan(self, task: str, tools: list[dict]) -> WorkflowPlan:
        prompt = self.build_prompt(task, tools)
        response = self.llm_client.generate(prompt)

        response = response.strip() #removing code fences if Gemini added them
        if response.startswith("```json"):
            response = response.removeprefix("```json").strip()
        if response.startswith("```"):
            response = response.removeprefix("```").strip()
        if response.endswith("```"):
            response = response.removesuffix("```").strip()

        plan_dict = json.loads(response)
        plan = WorkflowPlan.model_validate(plan_dict)

        return plan
