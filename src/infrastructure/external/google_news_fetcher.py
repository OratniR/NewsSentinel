import asyncio
import logging
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Dict, List, Optional

import feedparser

from src.domain.models import utc_now
from src.domain.rules import build_google_news_when_operator, parse_published_at

logger = logging.getLogger(__name__)

DATE_OPERATOR_PATTERN = re.compile(r"\b(?:when|after|before):", re.IGNORECASE)


class GoogleNewsFetcher:
    BASE_URL = "https://news.google.com/rss/search"

    def __init__(self, language: str = "en-US", region: str = "US") -> None:
        self.language = language
        self.region = region
        self.ceid = f"{region}:{language.split('-')[0]}"
        self._executor = ThreadPoolExecutor(max_workers=3)

    def build_effective_query(
        self,
        query: str,
        since: Optional[datetime] = None,
        now: Optional[datetime] = None,
    ) -> str:
        effective_query = query
        if since is not None and not DATE_OPERATOR_PATTERN.search(query):
            when_operator = build_google_news_when_operator(since, now or utc_now())
            effective_query = f"{query.strip()} {when_operator}".strip()
        return effective_query

    async def fetch(
        self, query: str, since: Optional[datetime] = None
    ) -> List[Dict[str, str]]:
        """
        Fetch news from Google News RSS asynchronously.
        Returns a list of dicts with keys: title, link, published, summary, source.
        """
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            self._executor, self._fetch_sync, query, since
        )

    def _fetch_sync(
        self, query: str, since: Optional[datetime] = None
    ) -> List[Dict[str, str]]:
        effective_query = self.build_effective_query(query, since=since)

        encoded_query = urllib.parse.quote(effective_query)
        url = f"{self.BASE_URL}?q={encoded_query}&hl={self.language}&gl={self.region}&ceid={self.ceid}"

        feed = feedparser.parse(url)

        dated_results: List[tuple[Optional[datetime], Dict[str, str]]] = []
        for entry in feed.entries:
            published_raw = entry.get("published") or entry.get("updated") or ""
            article: Dict[str, str] = {
                "title": entry.get("title", ""),
                "link": entry.get("link", ""),
                "published": published_raw,
                "summary": entry.get("summary", ""),
                "source": entry.get("source", {}).get("title", ""),
            }
            dated_results.append((parse_published_at(published_raw), article))

        dated_results.sort(
            key=lambda item: (
                item[0] is not None,
                item[0] or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        articles = [article for _, article in dated_results]
        logger.info(
            "Fetched %d articles from Google News RSS (query=%r)",
            len(articles),
            effective_query,
        )
        if logger.isEnabledFor(logging.DEBUG):
            for idx, article in enumerate(articles, start=1):
                logger.debug(
                    "  [%d] published=%r source=%r title=%r link=%s",
                    idx,
                    article["published"],
                    article["source"],
                    article["title"],
                    article["link"],
                )
        return articles
