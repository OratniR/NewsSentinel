import pytest
from unittest.mock import MagicMock, patch, AsyncMock
from src.infrastructure.external.gemini_service import GeminiService


@pytest.fixture
def mock_genai():
    with patch("src.infrastructure.external.gemini_service.genai") as mock:
        yield mock


@pytest.mark.asyncio
async def test_gemini_service_init_api_key(mock_genai):
    service = GeminiService(api_key="test_key")
    mock_genai.configure.assert_called_with(api_key="test_key")
    mock_genai.GenerativeModel.assert_called_once()
    assert service.model is not None


@pytest.mark.asyncio
async def test_gemini_service_analyze_relevance_success(mock_genai):
    # Setup mock model
    mock_model = MagicMock()
    mock_response = MagicMock()
    mock_response.text = '{"score": 8, "reasoning": "Test reasoning", "notify": true}'
    mock_model.generate_content_async = AsyncMock(return_value=mock_response)

    mock_genai.GenerativeModel.return_value = mock_model

    service = GeminiService(api_key="test_key")
    result = await service.analyze_relevance(
        "test hypothesis", {"title": "Title", "summary": "Summary"}
    )

    assert result["score"] == 8
    assert result["reasoning"] == "Test reasoning"
    assert result["notify"] is True


@pytest.mark.asyncio
async def test_gemini_service_analyze_relevance_json_error(mock_genai):
    # Setup mock model with invalid JSON response
    mock_model = MagicMock()
    mock_response = MagicMock()
    mock_response.text = "Invalid JSON"
    mock_model.generate_content_async = AsyncMock(return_value=mock_response)

    mock_genai.GenerativeModel.return_value = mock_model

    service = GeminiService(api_key="test_key")
    result = await service.analyze_relevance("test hypothesis", {"title": "Title"})

    assert result["score"] == 0
    assert "AI response blocked or empty" in result["reasoning"]


@pytest.mark.asyncio
async def test_gemini_service_no_auth():
    with patch(
        "src.infrastructure.external.gemini_service.os.getenv", return_value=None
    ):
        service = GeminiService()  # No key provided
        assert service.model is None

        result = await service.analyze_relevance("h", {})
        assert result["score"] == 0
        assert "Auth missing" in result["reasoning"]
