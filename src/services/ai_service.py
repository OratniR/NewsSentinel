import google.generativeai as genai
import os
import json
from typing import Dict, Any
import logging


class GeminiService:
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv("GOOGLE_API_KEY")
        if self.api_key:
            genai.configure(api_key=self.api_key)
            self.model = genai.GenerativeModel(
                "gemini-1.5-flash",
                generation_config={"response_mime_type": "application/json"},
            )
        else:
            self.model = None
            logging.warning("GOOGLE_API_KEY not found. AI service will not work.")

    async def analyze_relevance(
        self, hypothesis: str, article: Dict[str, str]
    ) -> Dict[str, Any]:
        if not self.model:
            return {
                "score": 0,
                "reasoning": "API Key missing. Cannot analyze.",
                "notify": False,
            }

        prompt = f"""
You are a specialized market intelligence analyst.
Your job is to filter news based on a specific user hypothesis.

User Hypothesis: "{hypothesis}"

Input Article:
Title: "{article.get("title")}"
Snippet: "{article.get("summary")}"
Source: "{article.get("source")}"

Analyze the article.
1. Assign a Relevance Score (0-10).
   - 10: Critical update directly impacting the hypothesis.
   - 0: Irrelevant.
2. Provide a 1-sentence reasoning.

Return JSON:
{{
  "score": int,
  "reasoning": str,
  "notify": bool  // True if score >= 7
}}
"""
        try:
            response = await self.model.generate_content_async(prompt)
            result = json.loads(response.text)
            return result
        except Exception as e:
            logging.error(f"AI Analysis failed: {e}")
            return {
                "score": 0,
                "reasoning": f"Analysis failed: {str(e)}",
                "notify": False,
            }
