import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, cast

import openai
from dotenv import load_dotenv
from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from src.domain.ports import AnalysisResult, IAIService
from src.domain.prompts import PromptConfig, render_prompt

logger = logging.getLogger(__name__)

NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
DEFAULT_EXTRA_BODY: Dict[str, Any] = {
    "chat_template_kwargs": {"enable_thinking": True},
    "reasoning_budget": 16384,
}
INVALID_JSON_REASONING = "AI response blocked or empty (Invalid JSON)"


@dataclass(frozen=True)
class ParsedAnalysis:
    score: int
    reasoning: str
    notify: bool
    parse_ok: bool
    error_message: Optional[str] = None


def parse_analysis_response_detailed(raw_text: str) -> ParsedAnalysis:
    """Parse and validate JSON analysis output (score 0-10 int, str reasoning, bool notify)."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        cleaned = cleaned.strip()

    if not cleaned:
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message="empty response",
        )

    try:
        parsed = json.loads(cleaned)
    except ValueError:
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message="invalid JSON",
        )

    if not isinstance(parsed, dict):
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message="JSON root is not an object",
        )

    raw_score = parsed.get("score")
    if not isinstance(raw_score, int) or isinstance(raw_score, bool):
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message=f"invalid score type: {raw_score!r}",
        )

    if not (0 <= raw_score <= 10):
        return ParsedAnalysis(
            score=0,
            reasoning=f"AI response invalid (score out of range: {raw_score})",
            notify=False,
            parse_ok=False,
            error_message=f"score out of range: {raw_score}",
        )

    raw_reasoning = parsed.get("reasoning")
    if not isinstance(raw_reasoning, str):
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message=f"invalid reasoning type: {type(raw_reasoning).__name__}",
        )

    raw_notify = parsed.get("notify")
    if not isinstance(raw_notify, bool):
        return ParsedAnalysis(
            score=0,
            reasoning=INVALID_JSON_REASONING,
            notify=False,
            parse_ok=False,
            error_message=f"invalid notify type: {raw_notify!r}",
        )

    return ParsedAnalysis(
        score=raw_score,
        reasoning=raw_reasoning,
        notify=raw_notify,
        parse_ok=True,
    )


def parse_analysis_response(raw_text: str) -> Dict[str, Any]:
    """Parse JSON analysis output into summary dict format."""
    parsed = parse_analysis_response_detailed(raw_text)
    return {
        "score": parsed.score,
        "reasoning": parsed.reasoning,
        "notify": parsed.notify,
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
        result = await self.analyze_relevance_detailed(hypothesis, article)
        return result.to_summary_dict()

    async def analyze_relevance_detailed(
        self,
        hypothesis: str,
        article: Dict[str, str],
        *,
        prompt_config: Optional[PromptConfig] = None,
        min_score: int = 7,
    ) -> AnalysisResult:
        cfg = prompt_config or PromptConfig(model_name=self.model_name)
        effective_model = cfg.model_name or self.model_name
        rendered = render_prompt(
            cfg.system_prompt,
            cfg.user_prompt_template,
            hypothesis=hypothesis,
            article=article,
            min_score=min_score,
        )

        if self.client is None:
            return AnalysisResult(
                score=0,
                reasoning="Auth missing. Cannot analyze.",
                notify=False,
                parse_ok=False,
                raw_response="",
                thinking_content="",
                rendered_prompt_hash=rendered.prompt_hash,
                model_name=effective_model,
                temperature=cfg.temperature,
                top_p=cfg.top_p,
                latency_ms=0,
                error_message="Auth missing. Cannot analyze.",
            )

        messages = cast(list[ChatCompletionMessageParam], rendered.to_messages())
        max_retries = 3
        base_delay = 2
        started = time.perf_counter()

        for attempt in range(max_retries):
            try:
                completion = await self.client.chat.completions.create(
                    model=effective_model,
                    messages=messages,
                    temperature=cfg.temperature,
                    top_p=cfg.top_p,
                    max_tokens=16384,
                    extra_body=DEFAULT_EXTRA_BODY,
                    stream=True,
                )
                content_parts: list[str] = []
                thinking_parts: list[str] = []
                async for chunk in completion:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    reasoning_piece = getattr(delta, "reasoning_content", None)
                    if isinstance(reasoning_piece, str) and reasoning_piece:
                        thinking_parts.append(reasoning_piece)
                    delta_content = delta.content
                    if delta_content is not None:
                        content_parts.append(delta_content)

                latency_ms = int((time.perf_counter() - started) * 1000)
                raw_text = "".join(content_parts)
                thinking_text = "".join(thinking_parts)
                parsed = parse_analysis_response_detailed(raw_text)

                if not parsed.parse_ok:
                    logger.warning(
                        "NVIDIA returned invalid response (%s).",
                        parsed.error_message,
                    )
                    logger.debug("Invalid raw response excerpt: %s", raw_text[:500])
                else:
                    logger.debug(
                        "NVIDIA analyzed model=%s latency=%dms score=%d notify=%s thinking_chars=%d",
                        effective_model,
                        latency_ms,
                        parsed.score,
                        parsed.notify,
                        len(thinking_text),
                    )

                return AnalysisResult(
                    score=parsed.score,
                    reasoning=parsed.reasoning,
                    notify=parsed.notify,
                    parse_ok=parsed.parse_ok,
                    raw_response=raw_text,
                    thinking_content=thinking_text,
                    rendered_prompt_hash=rendered.prompt_hash,
                    model_name=effective_model,
                    temperature=cfg.temperature,
                    top_p=cfg.top_p,
                    latency_ms=latency_ms,
                    error_message=parsed.error_message,
                )

            except openai.RateLimitError as e:
                if attempt == max_retries - 1:
                    latency_ms = int((time.perf_counter() - started) * 1000)
                    logger.error(f"Quota exceeded after {max_retries} retries: {e}")
                    return AnalysisResult(
                        score=0,
                        reasoning="Rate limit exceeded (Quota)",
                        notify=False,
                        parse_ok=False,
                        raw_response="",
                        thinking_content="",
                        rendered_prompt_hash=rendered.prompt_hash,
                        model_name=effective_model,
                        temperature=cfg.temperature,
                        top_p=cfg.top_p,
                        latency_ms=latency_ms,
                        error_message="Rate limit exceeded (Quota)",
                    )

                wait_time = base_delay * (2**attempt)
                logger.warning(f"Quota exceeded (429). Retrying in {wait_time}s...")
                await asyncio.sleep(wait_time)

            except (openai.OpenAIError, ValueError, TypeError) as e:
                latency_ms = int((time.perf_counter() - started) * 1000)
                logger.error(f"AI Analysis failed: {e}")
                return AnalysisResult(
                    score=0,
                    reasoning=f"Analysis failed: {e}",
                    notify=False,
                    parse_ok=False,
                    raw_response="",
                    thinking_content="",
                    rendered_prompt_hash=rendered.prompt_hash,
                    model_name=effective_model,
                    temperature=cfg.temperature,
                    top_p=cfg.top_p,
                    latency_ms=latency_ms,
                    error_message=f"Analysis failed: {e}",
                )

        latency_ms = int((time.perf_counter() - started) * 1000)
        return AnalysisResult(
            score=0,
            reasoning="Max retries exceeded",
            notify=False,
            parse_ok=False,
            raw_response="",
            thinking_content="",
            rendered_prompt_hash=rendered.prompt_hash,
            model_name=effective_model,
            temperature=cfg.temperature,
            top_p=cfg.top_p,
            latency_ms=latency_ms,
            error_message="Max retries exceeded",
        )
