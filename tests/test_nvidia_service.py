from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import openai
import pytest

from src.infrastructure.external.nvidia_service import (
    DEFAULT_EXTRA_BODY,
    DEFAULT_NVIDIA_MODEL,
    NVIDIA_BASE_URL,
    NvidiaService,
    parse_analysis_response,
    parse_analysis_response_detailed,
)


async def _async_iter(items):
    for item in items:
        yield item


def _make_chunk(content=None, reasoning_content=None, has_choices=True):
    if not has_choices:
        return SimpleNamespace(choices=[])
    delta = SimpleNamespace(content=content, reasoning_content=reasoning_content)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _rate_limit_error() -> openai.RateLimitError:
    req = httpx.Request("POST", f"{NVIDIA_BASE_URL}/chat/completions")
    resp = httpx.Response(429, request=req)
    return openai.RateLimitError("rate limit exceeded", response=resp, body=None)


def test_nvidia_service_init_from_env_and_load_dotenv():
    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv") as mock_dotenv,
        patch(
            "src.infrastructure.external.nvidia_service.os.getenv",
            return_value="env_nv_key",
        ) as mock_getenv,
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI"
        ) as mock_async_openai,
    ):
        service = NvidiaService()

    mock_dotenv.assert_called_once_with()
    mock_getenv.assert_called_once_with("NVIDIA_API_KEY")
    mock_async_openai.assert_called_once_with(
        base_url="https://integrate.api.nvidia.com/v1",
        api_key="env_nv_key",
    )
    assert service.client is mock_async_openai.return_value


@pytest.mark.asyncio
async def test_nvidia_service_analyze_relevance_streaming_and_fenced_json():
    chunks = [
        _make_chunk(has_choices=False),
        _make_chunk(content=None, reasoning_content="Let me think... "),
        _make_chunk(content="```json\n", reasoning_content="Still thinking"),
        _make_chunk(content='{"score": 9, '),
        _make_chunk(content='"reasoning": "Direct impact", "notify": true}'),
        _make_chunk(content="\n```"),
    ]

    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(return_value=_async_iter(chunks))

    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv"),
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI",
            return_value=mock_client,
        ),
    ):
        service = NvidiaService(api_key="test_key")
        detailed = await service.analyze_relevance_detailed(
            "AI chip demand",
            {"title": "NVIDIA surges", "summary": "Record demand", "source": "News"},
            min_score=8,
        )

    assert detailed.to_summary_dict() == {
        "score": 9,
        "reasoning": "Direct impact",
        "notify": True,
    }
    assert detailed.parse_ok is True
    assert detailed.thinking_content == "Let me think... Still thinking"
    assert '"score": 9' in detailed.raw_response
    assert detailed.latency_ms >= 0
    assert len(detailed.rendered_prompt_hash) == 64

    mock_client.chat.completions.create.assert_awaited_once()
    call_kwargs = mock_client.chat.completions.create.await_args.kwargs
    assert call_kwargs["model"] == DEFAULT_NVIDIA_MODEL
    assert call_kwargs["temperature"] == 0.2
    assert call_kwargs["top_p"] == 0.95
    assert call_kwargs["max_tokens"] == 16384
    assert call_kwargs["extra_body"] == DEFAULT_EXTRA_BODY
    assert call_kwargs["stream"] is True
    assert call_kwargs["messages"][0]["role"] == "system"
    assert call_kwargs["messages"][1]["role"] == "user"
    assert "AI chip demand" in call_kwargs["messages"][1]["content"]
    assert "score >= 8" in call_kwargs["messages"][1]["content"]


@pytest.mark.asyncio
async def test_nvidia_service_analyze_relevance_invalid_json():
    chunks = [_make_chunk(content="Not valid JSON at all")]
    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(return_value=_async_iter(chunks))

    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv"),
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI",
            return_value=mock_client,
        ),
    ):
        service = NvidiaService(api_key="test_key")
        result = await service.analyze_relevance("hypothesis", {"title": "Title"})

    assert result == {
        "score": 0,
        "reasoning": "AI response blocked or empty (Invalid JSON)",
        "notify": False,
    }


def test_parse_analysis_response_handles_fences_and_non_dict():
    fenced = '  ```\n{"score": 5, "reasoning": "ok", "notify": false}\n```  '
    assert parse_analysis_response(fenced) == {
        "score": 5,
        "reasoning": "ok",
        "notify": False,
    }
    assert parse_analysis_response("[1, 2, 3]") == {
        "score": 0,
        "reasoning": "AI response blocked or empty (Invalid JSON)",
        "notify": False,
    }


@pytest.mark.parametrize(
    "raw_json,expected_err_substr",
    [
        (
            '{"score": 15, "reasoning": "Too high", "notify": true}',
            "score out of range: 15",
        ),
        (
            '{"score": -1, "reasoning": "Negative", "notify": false}',
            "score out of range: -1",
        ),
        (
            '{"score": true, "reasoning": "Bool score", "notify": true}',
            "invalid score type",
        ),
        ('{"score": 7, "reasoning": 123, "notify": true}', "invalid reasoning type"),
        ('{"score": 7, "reasoning": "ok", "notify": "yes"}', "invalid notify type"),
    ],
)
def test_parse_score_out_of_range(raw_json, expected_err_substr):
    parsed = parse_analysis_response_detailed(raw_json)
    assert parsed.parse_ok is False
    assert parsed.score == 0
    assert parsed.notify is False
    assert parsed.error_message is not None
    assert expected_err_substr in parsed.error_message


@pytest.mark.asyncio
async def test_nvidia_service_missing_api_key():
    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv"),
        patch(
            "src.infrastructure.external.nvidia_service.os.getenv", return_value=None
        ),
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI"
        ) as mock_async_openai,
    ):
        service = NvidiaService()
        assert service.client is None
        mock_async_openai.assert_not_called()

        result = await service.analyze_relevance("h", {})
        assert result == {
            "score": 0,
            "reasoning": "Auth missing. Cannot analyze.",
            "notify": False,
        }


@pytest.mark.asyncio
async def test_nvidia_service_rate_limit_retry_then_succeeds():
    chunks = [
        _make_chunk(content='{"score": 7, "reasoning": "Recovered", "notify": true}')
    ]
    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(
        side_effect=[
            _rate_limit_error(),
            _rate_limit_error(),
            _async_iter(chunks),
        ]
    )

    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv"),
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI",
            return_value=mock_client,
        ),
        patch(
            "src.infrastructure.external.nvidia_service.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep,
    ):
        service = NvidiaService(api_key="test_key")
        result = await service.analyze_relevance("hypothesis", {"title": "Title"})

    assert result == {"score": 7, "reasoning": "Recovered", "notify": True}
    assert mock_client.chat.completions.create.await_count == 3
    assert [call.args[0] for call in mock_sleep.await_args_list] == [2, 4]


@pytest.mark.asyncio
async def test_nvidia_service_rate_limit_exhausted():
    mock_client = MagicMock()
    mock_client.chat.completions.create = AsyncMock(side_effect=_rate_limit_error())

    with (
        patch("src.infrastructure.external.nvidia_service.load_dotenv"),
        patch(
            "src.infrastructure.external.nvidia_service.AsyncOpenAI",
            return_value=mock_client,
        ),
        patch(
            "src.infrastructure.external.nvidia_service.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep,
    ):
        service = NvidiaService(api_key="test_key")
        result = await service.analyze_relevance("hypothesis", {"title": "Title"})

    assert result == {
        "score": 0,
        "reasoning": "Rate limit exceeded (Quota)",
        "notify": False,
    }
    assert mock_client.chat.completions.create.await_count == 3
    assert [call.args[0] for call in mock_sleep.await_args_list] == [2, 4]
