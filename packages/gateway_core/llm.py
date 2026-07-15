import os
from google import genai

class LLMClient:
    def __init__(self , model:str = "gemini-2.5-flash"):
        api_key = os.getenv("GEMINI_API_KEY")

        if api_key is None:
            raise ValueError("GEMINI_API_KEY evironment variable is not set")
        
        self.client = genai.Client(api_key = api_key)
        self.model = model

    def generate(self, prompt :str) ->str:
        response = self.client.models.generate_content(model = self.model , contents = prompt)
        if response.text is None:
            raise ValueError("Gemini returned no text in response (possibly blocked or empty)")

        return response.text