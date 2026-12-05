import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

DEFAULT_INITIAL_LOOKBACK = timedelta(hours=24)


@dataclass(frozen=True)
class DatedArticle:
    article: dict[str, str]
    published_at: datetime


@dataclass(frozen=True)
class SkippedArticle:
    article: dict[str, str]
    published_at: datetime | None


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_published_at(raw: str | None) -> datetime | None:
    if not raw:
        return None

    value = raw.strip()
    if not value:
        return None

    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError, OverflowError):
        parsed = None

    if parsed is not None:
        return ensure_utc(parsed)

    iso_value = f"{value[:-1]}+00:00" if value.endswith(("Z", "z")) else value
    try:
        return ensure_utc(datetime.fromisoformat(iso_value))
    except (TypeError, ValueError):
        return None


def resolve_fetch_since(
    last_run_at: datetime | None,
    now: datetime,
    initial_lookback: timedelta = DEFAULT_INITIAL_LOOKBACK,
) -> datetime:
    if last_run_at is not None:
        return ensure_utc(last_run_at)
    return ensure_utc(now) - initial_lookback


def build_google_news_when_operator(since: datetime, now: datetime) -> str:
    elapsed = max(ensure_utc(now) - ensure_utc(since), timedelta(0))
    if elapsed <= timedelta(hours=48):
        hours = max(1, math.ceil(elapsed.total_seconds() / 3600) + 1)
        return f"when:{hours}h"

    days = math.ceil(elapsed.total_seconds() / 86400) + 1
    return f"when:{days}d"


def partition_articles_since(
    articles: Sequence[dict[str, str]], since: datetime
) -> tuple[list[DatedArticle], list[SkippedArticle]]:
    cutoff = ensure_utc(since)
    kept: list[DatedArticle] = []
    skipped: list[SkippedArticle] = []

    for article in articles:
        published_at = parse_published_at(article.get("published"))
        if published_at is None or published_at <= cutoff:
            skipped.append(SkippedArticle(article=article, published_at=published_at))
            continue
        kept.append(DatedArticle(article=article, published_at=published_at))

    kept.sort(key=lambda item: item.published_at, reverse=True)
    return kept, skipped


def filter_articles_since(
    articles: Sequence[dict[str, str]], since: datetime
) -> tuple[list[DatedArticle], int]:
    kept, skipped = partition_articles_since(articles, since)
    return kept, len(skipped)


def should_trigger_notification(analysis: dict[str, Any], min_score: int) -> bool:
    """
    Determines if a notification should be sent based on the analysis and monitor configuration.

    Args:
        analysis: Dictionary containing 'score' (int) and 'notify' (bool).
        min_score: The minimum score required to trigger a notification.

    Returns:
        bool: True if notification should be sent, False otherwise.
    """
    score: int = analysis.get("score", 0)
    explicit_notify: bool = analysis.get("notify", False)

    return explicit_notify or score >= min_score
