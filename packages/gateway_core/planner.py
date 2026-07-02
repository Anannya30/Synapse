from packages.gateway_core.planner_utils import build_planner_prompt

class Planner:
    def __init__(self):
        pass

    def build_prompt(self , task : str , tools : list[dict]) ->str: #coordinates the workflow planning process.
        return build_planner_prompt(task, tools)