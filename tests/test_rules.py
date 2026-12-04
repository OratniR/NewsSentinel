from datetime import datetime, timedelta, timezone

from src.domain.rules import (
    DEFAULT_INITIAL_LOOKBACK,
    build_google_news_when_operator,
    ensure_utc,
    filter_articles_since,
    parse_published_at,
    resolve_fetch_since,
    should_trigger_notification,
)


def test_should_trigger_notification_logic():
    assert (
        should_trigger_notification({"score": 5, "notify": False}, min_score=7) is False
    )
    assert (
        should_trigger_notification({"score": 7, "notify": False}, min_score=7) is True
    )
    assert (
        should_trigger_notification({"score": 9, "notify": False}, min_score=7) is True
    )
    assert (
        should_trigger_notification({"score": 2, "notify": True}, min_score=7) is True
    )
    assert should_trigger_notification({}, min_score=7) is False


def test_parse_published_at_formats_and_invalid_values():
    expected = datetime(2026, 1, 25, 10, 0, 0, tzinfo=timezone.utc)

    assert parse_published_at("Sun, 25 Jan 2026 10:00:00 GMT") == expected
    assert parse_published_at("Sun, 25 Jan 2026 19:00:00 +0900") == expected
    assert parse_published_at("2026-01-25T10:00:00Z") == expected
    assert parse_published_at("2026-01-25T12:00:00+02:00") == expected

    assert parse_published_at(None) is None
    assert parse_published_at("") is None
    assert parse_published_at("   ") is None
    assert parse_published_at("not-a-valid-date") is None


def test_resolve_fetch_since_handles_first_run_and_sqlite_naive_datetimes():
    now = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)

    assert resolve_fetch_since(None, now) == now - DEFAULT_INITIAL_LOOKBACK
    assert resolve_fetch_since(None, now, timedelta(hours=6)) == now - timedelta(
        hours=6
    )

    naive_last_run = datetime(2026, 1, 25, 8, 30, 0)
    assert resolve_fetch_since(naive_last_run, now) == datetime(
        2026, 1, 25, 8, 30, 0, tzinfo=timezone.utc
    )

    jst = timezone(timedelta(hours=9))
    aware_last_run = datetime(2026, 1, 25, 17, 30, 0, tzinfo=jst)
    assert resolve_fetch_since(aware_last_run, now) == datetime(
        2026, 1, 25, 8, 30, 0, tzinfo=timezone.utc
    )


def test_build_google_news_when_operator_boundaries():
    now = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)

    assert build_google_news_when_operator(now, now) == "when:1h"
    assert (
        build_google_news_when_operator(now + timedelta(minutes=10), now) == "when:1h"
    )
    assert (
        build_google_news_when_operator(now - timedelta(minutes=20), now) == "when:2h"
    )
    assert build_google_news_when_operator(now - timedelta(hours=1), now) == "when:2h"
    assert build_google_news_when_operator(now - timedelta(hours=24), now) == "when:25h"
    assert build_google_news_when_operator(now - timedelta(hours=48), now) == "when:49h"
    assert (
        build_google_news_when_operator(now - timedelta(hours=48, minutes=1), now)
        == "when:4d"
    )
    assert build_google_news_when_operator(now - timedelta(days=3), now) == "when:4d"


def test_filter_articles_since_enforces_strict_cutoff_and_newest_first_order():
    cutoff = datetime(2026, 1, 25, 10, 0, 0)
    articles = [
        {
            "title": "Newer Middle",
            "link": "http://example.com/middle",
            "published": "Sun, 25 Jan 2026 10:30:00 GMT",
        },
        {
            "title": "Exact Cutoff",
            "link": "http://example.com/exact",
            "published": "Sun, 25 Jan 2026 10:00:00 GMT",
        },
        {
            "title": "Older",
            "link": "http://example.com/older",
            "published": "Sun, 25 Jan 2026 09:59:59 GMT",
        },
        {
            "title": "Missing Date",
            "link": "http://example.com/missing",
        },
        {
            "title": "Unparseable Date",
            "link": "http://example.com/invalid",
            "published": "yesterdayish",
        },
        {
            "title": "Newest",
            "link": "http://example.com/newest",
            "published": "2026-01-25T11:45:00Z",
        },
    ]

    kept, skipped = filter_articles_since(articles, cutoff)

    assert skipped == 4
    assert [item.article["title"] for item in kept] == ["Newest", "Newer Middle"]
    assert kept[0].published_at == datetime(2026, 1, 25, 11, 45, 0, tzinfo=timezone.utc)
    assert kept[1].published_at == datetime(2026, 1, 25, 10, 30, 0, tzinfo=timezone.utc)
    assert ensure_utc(cutoff) == datetime(2026, 1, 25, 10, 0, 0, tzinfo=timezone.utc)
