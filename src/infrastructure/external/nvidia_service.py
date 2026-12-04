import asyncio
import json
import logging
import os
import re
from typing import Any, Dict, Optional, cast

import openai
from dotenv import load_dotenv
from openai import AsyncOpenAI

from src.domain.ports import IAIService

logger = logging.getLogger(__name__)

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_EXTRA_BODY: Dict[str, Any] = {
    "chat_template_kwargs": {"enable_thinking": True},
    "reasoning_budget": 16384,
}


def parse_analysis_response(raw_text: str) -> Dict[str, Any]:
    """Parse JSON analysis output, stripping optional markdown code fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()

    if cleaned:
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return cast(Dict[str, Any], parsed)
        except ValueError:
            pass

    return {
        "score": 0,
        "reasoning": "AI response blocked or empty (Invalid JSON)",
        "notify": False,
    }


class NvidiaService(IAIService):
    """AI relevance analyzer backed by NVIDIA's OpenAI-compatible API."""

    def __init__(
        self,
        api_key: str | None = None,
        model_name: str = DEFAULT_NVIDIA_MODEL,
        base_url: str = NVIDIA_BASE_URL,
    ) -> None:
        load_dotenv()
        self.model_name = model_name
        self.base_url = base_url
        resolved_key = api_key or os.getenv("NVIDIA_API_KEY")
        if resolved_key:
            self.client: Optional[AsyncOpenAI] = AsyncOpenAI(
                base_url=self.base_url,
                api_key=resolved_key,
            )
        else:
            self.client = None
            logger.warning("No NVIDIA API Key provided.")

    async def analyze_relevance(
        self, hypothesis: str, article: Dict[str, str]
    ) -> Dict[str, Any]:
        if self.client is None:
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
                completion = await self.client.chat.completions.create(
                    model=self.model_name,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                    top_p=0.95,
                    max_tokens=16384,
                    extra_body=DEFAULT_EXTRA_BODY,
                    stream=True,
                )
                content_parts: list[str] = []
                async for chunk in completion:
                    if not chunk.choices:
                        continue
                    delta_content = chunk.choices[0].delta.content
                    if delta_content is not None:
                        content_parts.append(delta_content)

                raw_text = "".join(content_parts)
                result = parse_analysis_response(raw_text)
                if result.get("reasoning") == (
                    "AI response blocked or empty (Invalid JSON)"
                ):
                    logger.warning("NVIDIA returned invalid/empty response.")
                return result

            except openai.RateLimitError as e:
                if attempt == max_retries - 1:
                    logger.error(f"Quota exceeded after {max_retries} retries: {e}")
                    return {
                        "score": 0,
                        "reasoning": "Rate limit exceeded (Quota)",
                        "notify": False,
                    }

                wait_time = base_delay * (2**attempt)
                logger.warning(f"Quota exceeded (429). Retrying in {wait_time}s...")
                await asyncio.sleep(wait_time)

            except (openai.OpenAIError, ValueError, TypeError) as e:
                logger.error(f"AI Analysis failed: {e}")
                return {
                    "score": 0,
                    "reasoning": f"Analysis failed: {e}",
                    "notify": False,
                }

        return {
            "score": 0,
            "reasoning": "Max retries exceeded",
            "notify": False,
        }
