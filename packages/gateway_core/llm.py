import os
from google import genai
from packages.shared.config import config

class LLMClient:
    def __init__(self , model:str | None = None):
        api_key = os.getenv("GEMINI_API_KEY")

        if api_key is None:
            raise ValueError("GEMINI_API_KEY environment variable is not set")

        self.client = genai.Client(api_key = api_key)
        self.model = model or config.GEMINI_MODEL

    def generate(self, prompt :str) ->str:
        response = self.client.models.generate_content(model = self.model , contents = prompt)
        if response.text is None:
            raise ValueError("Gemini returned no text in response (possibly blocked or empty)")

        return response.text