import google.generativeai as genai
import os
import json
import asyncio
from typing import Dict, Any, Optional, cast
import logging
from google.oauth2.credentials import Credentials
from google.api_core import exceptions


class GeminiService:
    def __init__(
        self,
        api_key: str | None = None,
        access_token: str | None = None,
        model_name: str = "gemini-1.5-flash",
    ) -> None:
        self.model_name = model_name
        self.model: Optional[Any] = None

        if access_token:
            # OAuth Mode
            creds = Credentials(token=access_token)  # type: ignore[no-untyped-call]
            genai.configure(credentials=creds)  # type: ignore[attr-defined]
            self.model = genai.GenerativeModel(  # type: ignore[attr-defined]
                self.model_name,
                generation_config={"response_mime_type": "application/json"},
            )
        elif api_key:
            # API Key Mode
            genai.configure(api_key=api_key)  # type: ignore[attr-defined]
            self.model = genai.GenerativeModel(  # type: ignore[attr-defined]
                self.model_name,
                generation_config={"response_mime_type": "application/json"},
            )
        else:
            # Try Env
            env_key = os.getenv("GOOGLE_API_KEY")
            if env_key:
                genai.configure(api_key=env_key)  # type: ignore[attr-defined]
                self.model = genai.GenerativeModel(  # type: ignore[attr-defined]
                    self.model_name,
                    generation_config={"response_mime_type": "application/json"},
                )
            else:
                self.model = None
                logging.warning("No Gemini API Key or OAuth Token provided.")

    async def analyze_relevance(
        self, hypothesis: str, article: Dict[str, str]
    ) -> Dict[str, Any]:
        if not self.model:
            return {
                "score": 0,
                "reasoning": "Auth missing. Cannot analyze.",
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
        max_retries = 3
        base_delay = 2

        for attempt in range(max_retries):
            try:
                response = await self.model.generate_content_async(prompt)

                # Safe access to text
                try:
                    result = json.loads(response.text)
                    return cast(Dict[str, Any], result)
                except ValueError:
                    # Often happens if blocked by safety filters or empty response
                    reason = "Unknown"
                    if response.candidates:
                        reason = (
                            f"Finish Reason: {response.candidates[0].finish_reason}"
                        )

                    logging.warning(f"Gemini returned invalid/empty response. {reason}")
                    return {
                        "score": 0,
                        "reasoning": f"AI response blocked or empty ({reason})",
                        "notify": False,
                    }

            except exceptions.ResourceExhausted as e:
                # 429 Error
                if attempt == max_retries - 1:
                    logging.error(f"Quota exceeded after {max_retries} retries: {e}")
                    return {
                        "score": 0,
                        "reasoning": "Rate limit exceeded (Quota)",
                        "notify": False,
                    }

                wait_time = base_delay * (2**attempt)
                logging.warning(f"Quota exceeded (429). Retrying in {wait_time}s...")
                await asyncio.sleep(wait_time)

            except Exception as e:
                logging.error(f"AI Analysis failed: {e}")
                return {
                    "score": 0,
                    "reasoning": f"Analysis failed: {str(e)}",
                    "notify": False,
                }

        return {
            "score": 0,
            "reasoning": "Max retries exceeded",
            "notify": False,
        }
