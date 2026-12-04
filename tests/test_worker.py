from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.application.worker import check_news_job
from src.domain.models import Monitor, NotificationLog, Setting
from src.domain.rules import ensure_utc

FIXED_NOW = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)


def _rfc2822(dt: datetime) -> str:
    return format_datetime(ensure_utc(dt), usegmt=True)


@pytest.fixture(autouse=True)
def no_rate_limit_sleep():
    with patch("src.application.worker.asyncio.sleep", new_callable=AsyncMock):
        yield


@pytest.fixture
def fixed_utc_now():
    with patch("src.application.worker.utc_now", return_value=FIXED_NOW):
        yield FIXED_NOW


@pytest_asyncio.fixture
async def test_db_session():
    """Creates an in-memory SQLite DB and yields an async session."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    TestSession = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with TestSession() as session:
        yield session

    await engine.dispose()


@pytest.fixture
def mock_fetcher():
    with patch("src.application.worker.GoogleNewsFetcher", autospec=True) as MockClass:
        mock_instance = MockClass.return_value
        mock_instance.fetch = AsyncMock(
            return_value=[
                {
                    "title": "Test News",
                    "link": "http://test.com/1",
                    "published": _rfc2822(FIXED_NOW - timedelta(minutes=15)),
                    "summary": "Summary",
                    "source": "Test Source",
                }
            ]
        )
        yield mock_instance


@pytest.fixture
def mock_nvidia():
    with patch("src.application.worker.NvidiaService", autospec=True) as MockClass:
        mock_instance = MockClass.return_value
        mock_instance.analyze_relevance = AsyncMock(
            return_value={"score": 8, "reasoning": "Relevant", "notify": True}
        )
        yield mock_instance


@pytest.fixture
def mock_notifier():
    with patch(
        "src.application.worker.NotificationService", autospec=True
    ) as MockClass:
        mock_instance = MockClass.return_value
        mock_instance.send_slack_notification = AsyncMock()
        yield mock_instance


@pytest.fixture
def active_monitor():
    return Monitor(
        name="Active Monitor",
        rss_query="python news",
        hypothesis="Python is growing",
        min_score=7,
        is_active=True,
    )


@pytest.fixture
def dummy_settings():
    return [
        Setting(key="nvidia_api_key", value="dummy_key"),
        Setting(key="slack_webhook_url", value="https://hooks.slack.com/services/XXX"),
    ]


@pytest.fixture
def patch_worker_session(test_db_session):
    """Patches the async_session in worker.py to use our test_db_session."""

    class MockSessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            return test_db_session

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("src.application.worker.async_session", MockSessionMaker()):
        yield


@pytest.mark.asyncio
async def test_check_news_job_success_flow(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_fetcher.fetch.assert_awaited_once_with(
        active_monitor.rss_query,
        since=fixed_utc_now - timedelta(hours=24),
    )
    mock_nvidia.analyze_relevance.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_awaited_once()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert logs[0].title == "Test News"
    assert logs[0].relevance_score == 8
    assert ensure_utc(logs[0].published_at) == fixed_utc_now - timedelta(minutes=15)

    await test_db_session.refresh(active_monitor)
    assert ensure_utc(active_monitor.last_run_at) == fixed_utc_now
    assert "Success" in active_monitor.last_run_status
    assert "Found 1 articles" in active_monitor.last_run_status
    assert "1 since last run" in active_monitor.last_run_status
    assert "1 new relevant" in active_monitor.last_run_status
    assert "Skipped 0 older, 0 dupes" in active_monitor.last_run_status
    assert "Threshold: 7" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_deduplication(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    existing_log = NotificationLog(
        monitor_id=active_monitor.id,
        article_url="http://test.com/1",
        title="Test News",
        relevance_score=9,
        reasoning="Old news",
    )
    test_db_session.add(existing_log)
    await test_db_session.commit()

    await check_news_job()

    mock_fetcher.fetch.assert_awaited_once_with(
        active_monitor.rss_query,
        since=fixed_utc_now - timedelta(hours=24),
    )
    mock_nvidia.analyze_relevance.assert_not_awaited()
    mock_notifier.send_slack_notification.assert_not_awaited()

    await test_db_session.refresh(active_monitor)
    assert "Skipped 0 older, 1 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_low_relevance(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    mock_nvidia.analyze_relevance.return_value = {
        "score": 2,
        "reasoning": "Not relevant",
        "notify": False,
    }

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_nvidia.analyze_relevance.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_not_awaited()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 0


@pytest.mark.asyncio
async def test_check_news_job_skips_articles_at_or_before_last_run_at(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    previous_run_naive = datetime(2026, 1, 25, 11, 0, 0)
    previous_run_utc = previous_run_naive.replace(tzinfo=timezone.utc)
    active_monitor.last_run_at = previous_run_naive

    newer_time = previous_run_utc + timedelta(minutes=20)
    mock_fetcher.fetch.return_value = [
        {
            "title": "Older Article",
            "link": "http://test.com/older",
            "published": _rfc2822(previous_run_utc - timedelta(minutes=5)),
            "summary": "Old",
            "source": "Source",
        },
        {
            "title": "Boundary Article",
            "link": "http://test.com/exact",
            "published": _rfc2822(previous_run_utc),
            "summary": "Exact",
            "source": "Source",
        },
        {
            "title": "Fresh Article",
            "link": "http://test.com/fresh",
            "published": _rfc2822(newer_time),
            "summary": "New",
            "source": "Source",
        },
    ]

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_fetcher.fetch.assert_awaited_once_with(
        active_monitor.rss_query,
        since=previous_run_utc,
    )
    mock_nvidia.analyze_relevance.assert_awaited_once()
    analyzed_article = mock_nvidia.analyze_relevance.await_args.args[1]
    assert analyzed_article["title"] == "Fresh Article"

    mock_notifier.send_slack_notification.assert_awaited_once()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert logs[0].title == "Fresh Article"
    assert ensure_utc(logs[0].published_at) == newer_time

    await test_db_session.refresh(active_monitor)
    assert ensure_utc(active_monitor.last_run_at) == fixed_utc_now
    assert "Found 3 articles" in active_monitor.last_run_status
    assert "1 since last run" in active_monitor.last_run_status
    assert "Skipped 2 older, 0 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_first_run_skips_articles_older_than_24_hours(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    recent_time = fixed_utc_now - timedelta(hours=2)
    mock_fetcher.fetch.return_value = [
        {
            "title": "Too Old",
            "link": "http://test.com/old",
            "published": _rfc2822(fixed_utc_now - timedelta(hours=25)),
            "summary": "Old",
            "source": "Source",
        },
        {
            "title": "Recent News",
            "link": "http://test.com/recent",
            "published": _rfc2822(recent_time),
            "summary": "Recent",
            "source": "Source",
        },
    ]

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_fetcher.fetch.assert_awaited_once_with(
        active_monitor.rss_query,
        since=fixed_utc_now - timedelta(hours=24),
    )
    mock_nvidia.analyze_relevance.assert_awaited_once()
    assert mock_nvidia.analyze_relevance.await_args.args[1]["title"] == "Recent News"
    mock_notifier.send_slack_notification.assert_awaited_once()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert ensure_utc(logs[0].published_at) == recent_time

    await test_db_session.refresh(active_monitor)
    assert ensure_utc(active_monitor.last_run_at) == fixed_utc_now
    assert "Skipped 1 older, 0 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_skips_missing_and_unparseable_published_dates(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    mock_fetcher.fetch.return_value = [
        {
            "title": "Missing Date",
            "link": "http://test.com/missing",
            "summary": "No published key",
            "source": "Source",
        },
        {
            "title": "Empty Date",
            "link": "http://test.com/empty",
            "published": "",
            "summary": "Empty published",
            "source": "Source",
        },
        {
            "title": "Bad Date",
            "link": "http://test.com/bad",
            "published": "not-a-timestamp",
            "summary": "Unparseable",
            "source": "Source",
        },
        {
            "title": "Valid Fresh",
            "link": "http://test.com/valid",
            "published": _rfc2822(fixed_utc_now - timedelta(minutes=30)),
            "summary": "Valid",
            "source": "Source",
        },
    ]

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_nvidia.analyze_relevance.assert_awaited_once()
    assert mock_nvidia.analyze_relevance.await_args.args[1]["title"] == "Valid Fresh"
    mock_notifier.send_slack_notification.assert_awaited_once()

    await test_db_session.refresh(active_monitor)
    assert "Found 4 articles" in active_monitor.last_run_status
    assert "1 since last run" in active_monitor.last_run_status
    assert "Skipped 3 older, 0 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_does_not_advance_last_run_at_on_error(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    previous_run_naive = datetime(2026, 1, 25, 9, 0, 0)
    active_monitor.last_run_at = previous_run_naive
    mock_fetcher.fetch.side_effect = RuntimeError("RSS unavailable")

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_nvidia.analyze_relevance.assert_not_awaited()
    mock_notifier.send_slack_notification.assert_not_awaited()

    await test_db_session.refresh(active_monitor)
    assert ensure_utc(active_monitor.last_run_at) == ensure_utc(previous_run_naive)
    assert active_monitor.last_run_status.startswith("Failed:")


@pytest.mark.asyncio
async def test_check_news_job_caps_analysis_at_10_non_duplicate_articles(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    articles = [
        {
            "title": f"Article {i}",
            "link": f"http://test.com/{i}",
            "published": _rfc2822(fixed_utc_now - timedelta(minutes=i)),
            "summary": f"Summary {i}",
            "source": "Source",
        }
        for i in range(1, 13)
    ]
    mock_fetcher.fetch.return_value = articles

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    test_db_session.add(
        NotificationLog(
            monitor_id=active_monitor.id,
            article_url="http://test.com/1",
            title="Article 1",
            relevance_score=9,
            reasoning="Already sent",
        )
    )
    await test_db_session.commit()

    await check_news_job()

    assert mock_nvidia.analyze_relevance.await_count == 10
    analyzed_titles = [
        call.args[1]["title"] for call in mock_nvidia.analyze_relevance.await_args_list
    ]
    assert analyzed_titles == [f"Article {i}" for i in range(2, 12)]

    await test_db_session.refresh(active_monitor)
    assert "Found 12 articles" in active_monitor.last_run_status
    assert "12 since last run" in active_monitor.last_run_status
    assert "Skipped 0 older, 1 dupes" in active_monitor.last_run_status
