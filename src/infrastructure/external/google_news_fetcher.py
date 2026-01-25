import feedparser  # type: ignore
import urllib.parse
from typing import List, Dict
import asyncio
from concurrent.futures import ThreadPoolExecutor


class GoogleNewsFetcher:
    BASE_URL = "https://news.google.com/rss/search"

    def __init__(self, language: str = "en-US", region: str = "US") -> None:
        self.language = language
        self.region = region
        self.ceid = f"{region}:{language.split('-')[0]}"
        self._executor = ThreadPoolExecutor(max_workers=3)

    async def fetch(self, query: str) -> List[Dict[str, str]]:
        """
        Fetch news from Google News RSS asynchronously.
        Returns a list of dicts with keys: title, link, published, summary, source.
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(self._executor, self._fetch_sync, query)

    def _fetch_sync(self, query: str) -> List[Dict[str, str]]:
        encoded_query = urllib.parse.quote(query)
        url = f"{self.BASE_URL}?q={encoded_query}&hl={self.language}&gl={self.region}&ceid={self.ceid}"

        feed = feedparser.parse(url)

        results = []
        for entry in feed.entries:
            results.append(
                {
                    "title": entry.get("title", ""),
                    "link": entry.get("link", ""),
                    "published": entry.get("published", ""),
                    "summary": entry.get("summary", ""),  # Snippet
                    "source": entry.get("source", {}).get("title", ""),
                }
            )

        return results
