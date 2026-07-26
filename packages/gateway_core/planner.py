from packages.gateway_core.planner_utils import build_planner_prompt
from packages.gateway_core.planner_models import WorkflowPlan
from packages.gateway_core.llm import LLMClient
from packages.gateway_core.validator import PlanningError
from pydantic import ValidationError
import json


class Planner:
    def __init__(self, llm_client: LLMClient | None = None):
        self.llm_client = llm_client or LLMClient()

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
    
    def generate_valid_plan(self , task:str , tools:list[dict] , validator) ->WorkflowPlan:
        error_message:str | None = None
        try:
            plan = self.generate_plan(task , tools)
            if not plan.steps:
                raise PlanningError("Plan has no steps")
            validator.validate(plan , tools)
            return plan
        except(json.JSONDecodeError , ValidationError , PlanningError) as e:
            error_message=str(e)

        repair_prompt = (
            self.build_prompt(task , tools)
            + f"\n\nYour previous attempt failed with this error:\n{error_message}\n"
            + "Return a corrected plan as raw JSON only. No fences, no explanation."
        )
        try:
            response = self.llm_client.generate(repair_prompt)
            response = response.strip()
            if response.startswith("```json"):
                response = response.removeprefix("```json").strip()
            if response.startswith("```"):
                response = response.removeprefix("```").strip()
            if response.endswith("```"):
                response = response.removesuffix("```").strip()
            
            plan = WorkflowPlan.model_validate(json.loads(response))
            if not plan.steps:
                raise PlanningError("Plan has no steps")
            validator.validate(plan , tools)
            return plan
        except(json.JSONDecodeError , ValidationError , PlanningError) as e:
            raise PlanningError(
                f"Could not generate a valid plan after one repair attempt: {e}"
            ) from e 