import pytest
from unittest.mock import MagicMock, patch
from src.infrastructure.external.google_news_fetcher import GoogleNewsFetcher


@pytest.mark.asyncio
async def test_google_news_fetcher_fetch():
    # Mock feed data
    mock_entry = MagicMock()
    mock_entry.get.side_effect = lambda key, default=None: {
        "title": "Test Article",
        "link": "http://example.com/article",
        "published": "Mon, 25 Jan 2026 10:00:00 GMT",
        "summary": "This is a test summary.",
        "source": {"title": "Test Source"},
    }.get(key, default)

    # Handle nested source.title lookup separately or refine side_effect if needed
    # But dictionary access in the code is: entry.get("source", {}).get("title", "")
    # The above lambda returns a dict for "source", which has a get method (since it's a dict).
    # Wait, the code uses `entry.get("source", {}).get("title", "")`.
    # If `entry.get` returns a dict, `.get("title")` works.

    mock_feed = MagicMock()
    mock_feed.entries = [mock_entry]

    with patch(
        "src.infrastructure.external.google_news_fetcher.feedparser.parse",
        return_value=mock_feed,
    ) as mock_parse:
        fetcher = GoogleNewsFetcher()
        results = await fetcher.fetch("test query")

        # Verify parsing
        assert len(results) == 1
        article = results[0]
        assert article["title"] == "Test Article"
        assert article["link"] == "http://example.com/article"
        assert article["source"] == "Test Source"

        # Verify URL construction
        mock_parse.assert_called_once()
        call_args = mock_parse.call_args[0][0]
        assert "q=test%20query" in call_args
        assert "hl=en-US" in call_args
