from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch
import urllib.parse

import pytest

from src.infrastructure.external.google_news_fetcher import GoogleNewsFetcher


def _make_entry(data: dict) -> MagicMock:
    entry = MagicMock()
    entry.get.side_effect = lambda key, default=None: data.get(key, default)
    return entry


@pytest.mark.asyncio
async def test_google_news_fetcher_fetch_without_since():
    mock_entry = _make_entry(
        {
            "title": "Test Article",
            "link": "http://example.com/article",
            "published": "Sun, 25 Jan 2026 10:00:00 GMT",
            "summary": "This is a test summary.",
            "source": {"title": "Test Source"},
        }
    )

    mock_feed = MagicMock()
    mock_feed.entries = [mock_entry]

    with patch(
        "src.infrastructure.external.google_news_fetcher.feedparser.parse",
        return_value=mock_feed,
    ) as mock_parse:
        fetcher = GoogleNewsFetcher()
        results = await fetcher.fetch("test query")

        assert len(results) == 1
        article = results[0]
        assert article["title"] == "Test Article"
        assert article["link"] == "http://example.com/article"
        assert article["published"] == "Sun, 25 Jan 2026 10:00:00 GMT"
        assert article["source"] == "Test Source"

        mock_parse.assert_called_once()
        called_url = mock_parse.call_args[0][0]
        query_param = urllib.parse.parse_qs(urllib.parse.urlparse(called_url).query)[
            "q"
        ][0]
        assert query_param == "test query"
        assert "hl=en-US" in called_url


@pytest.mark.asyncio
async def test_google_news_fetcher_appends_when_operator_when_since_provided():
    fixed_now = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)
    since = fixed_now - timedelta(hours=3)

    mock_feed = MagicMock()
    mock_feed.entries = []

    with (
        patch(
            "src.infrastructure.external.google_news_fetcher.utc_now",
            return_value=fixed_now,
        ),
        patch(
            "src.infrastructure.external.google_news_fetcher.feedparser.parse",
            return_value=mock_feed,
        ) as mock_parse,
    ):
        fetcher = GoogleNewsFetcher()
        await fetcher.fetch("AI semiconductor", since=since)

        called_url = mock_parse.call_args[0][0]
        query_param = urllib.parse.parse_qs(urllib.parse.urlparse(called_url).query)[
            "q"
        ][0]
        assert query_param == "AI semiconductor when:4h"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "existing_query",
    [
        "AI news when:7d",
        "AI news after:2026-01-01",
        "AI news BEFORE:2026-01-20",
    ],
)
async def test_google_news_fetcher_preserves_existing_date_operator(existing_query):
    fixed_now = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)
    since = fixed_now - timedelta(hours=2)

    mock_feed = MagicMock()
    mock_feed.entries = []

    with (
        patch(
            "src.infrastructure.external.google_news_fetcher.utc_now",
            return_value=fixed_now,
        ),
        patch(
            "src.infrastructure.external.google_news_fetcher.feedparser.parse",
            return_value=mock_feed,
        ) as mock_parse,
    ):
        fetcher = GoogleNewsFetcher()
        await fetcher.fetch(existing_query, since=since)

        called_url = mock_parse.call_args[0][0]
        query_param = urllib.parse.parse_qs(urllib.parse.urlparse(called_url).query)[
            "q"
        ][0]
        assert query_param == existing_query


@pytest.mark.asyncio
async def test_google_news_fetcher_orders_newest_first_with_undated_last():
    entries = [
        _make_entry(
            {
                "title": "Older",
                "link": "http://example.com/older",
                "published": "Sun, 25 Jan 2026 08:00:00 GMT",
                "source": {"title": "S1"},
            }
        ),
        _make_entry(
            {
                "title": "Undated",
                "link": "http://example.com/undated",
                "source": {"title": "S2"},
            }
        ),
        _make_entry(
            {
                "title": "Newest via updated",
                "link": "http://example.com/newest",
                "updated": "2026-01-25T11:30:00Z",
                "source": {"title": "S3"},
            }
        ),
        _make_entry(
            {
                "title": "Middle",
                "link": "http://example.com/middle",
                "published": "Sun, 25 Jan 2026 10:00:00 GMT",
                "source": {"title": "S4"},
            }
        ),
        _make_entry(
            {
                "title": "Invalid Date",
                "link": "http://example.com/invalid",
                "published": "garbage-date",
                "source": {"title": "S5"},
            }
        ),
    ]

    mock_feed = MagicMock()
    mock_feed.entries = entries

    with patch(
        "src.infrastructure.external.google_news_fetcher.feedparser.parse",
        return_value=mock_feed,
    ):
        fetcher = GoogleNewsFetcher()
        results = await fetcher.fetch("test query")

    assert [item["title"] for item in results] == [
        "Newest via updated",
        "Middle",
        "Older",
        "Undated",
        "Invalid Date",
    ]
    assert results[0]["published"] == "2026-01-25T11:30:00Z"
