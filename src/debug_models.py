import os
import google.generativeai as genai
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

api_key = os.getenv("GOOGLE_API_KEY")

if not api_key:
    print("Error: GOOGLE_API_KEY not found in environment variables.")
else:
    # Configure the library
    genai.configure(api_key=api_key)

    print(f"Using google-generativeai version: {genai.__version__}")
    print("Available models:")
    try:
        for model in genai.list_models():
            print(f"- {model.name}")
    except Exception as e:
        print(f"Failed to list models: {e}")
