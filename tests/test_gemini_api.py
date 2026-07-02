from dotenv import load_dotenv
from google import genai
import os
load_dotenv()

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