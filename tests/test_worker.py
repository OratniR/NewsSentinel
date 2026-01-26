import pytest
import pytest_asyncio
from unittest.mock import patch, AsyncMock
from sqlmodel import SQLModel, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from src.application.worker import check_news_job
from src.domain.models import Monitor, NotificationLog, Setting

# --- Fixtures (Arrange) ---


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
        # Default behavior: Return 1 article
        mock_instance.fetch = AsyncMock(
            return_value=[
                {
                    "title": "Test News",
                    "link": "http://test.com/1",
                    "summary": "Summary",
                    "source": "Test Source",
                }
            ]
        )
        yield mock_instance


@pytest.fixture
def mock_gemini():
    with patch("src.application.worker.GeminiService", autospec=True) as MockClass:
        mock_instance = MockClass.return_value
        # Default behavior: Relevant article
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
def active_monitor(test_db_session):
    """Creates a standard active monitor in the DB."""
    monitor = Monitor(
        name="Active Monitor",
        rss_query="python news",
        hypothesis="Python is growing",
        min_score=7,
        is_active=True,
    )
    # We can't use async fixture in sync way, but we can't easily execute async code in sync fixture.
    # So we handle DB addition in the test or make this an async fixture used by the test.
    # However, to keep it simple, let's just return the object and let the test add it.
    # Or better: make this an async fixture (pytest-asyncio supports it).
    return monitor


@pytest.fixture
def dummy_settings(test_db_session):
    """Creates necessary settings in DB."""
    return [
        Setting(key="gemini_api_key", value="dummy_key"),
        Setting(key="slack_webhook_url", value="https://hooks.slack.com/services/XXX"),
    ]


# --- Helper to patch the session used within the worker ---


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


# --- Tests (Act & Assert) ---


@pytest.mark.asyncio
async def test_check_news_job_success_flow(
    test_db_session,
    mock_fetcher,
    mock_gemini,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    """
    Scenario: Standard success flow.
    1. Monitor exists.
    2. News is fetched.
    3. News is relevant (Score 8 > 7).
    4. Notification is sent.
    5. Log is saved.
    """
    # Arrange: Setup DB state
    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    # Act
    await check_news_job()

    # Assert: External Calls
    mock_fetcher.fetch.assert_awaited_once_with(active_monitor.rss_query)
    mock_gemini.analyze_relevance.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_awaited_once()

    # Assert: DB Side Effects
    # 1. Check Log
    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert logs[0].title == "Test News"
    assert logs[0].relevance_score == 8

    # 2. Check Monitor Status Update
    await test_db_session.refresh(active_monitor)
    assert active_monitor.last_run_at is not None
    assert "Success" in active_monitor.last_run_status
    assert "Found 1 articles" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_deduplication(
    test_db_session,
    mock_fetcher,
    mock_gemini,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    """
    Scenario: Article was already notified.
    1. Log exists for the URL.
    2. Fetcher returns same URL.
    3. Should SKIP analysis and notification.
    """
    # Arrange
    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()  # Get IDs

    # Pre-existing log
    existing_log = NotificationLog(
        monitor_id=active_monitor.id,
        article_url="http://test.com/1",  # Matches mock_fetcher default
        title="Test News",
        relevance_score=9,
        reasoning="Old news",
    )
    test_db_session.add(existing_log)
    await test_db_session.commit()

    # Act
    await check_news_job()

    # Assert
    mock_fetcher.fetch.assert_awaited_once()
    mock_gemini.analyze_relevance.assert_not_awaited()  # Should be skipped
    mock_notifier.send_slack_notification.assert_not_awaited()  # Should be skipped

    # Check status
    await test_db_session.refresh(active_monitor)
    assert "Skipped 1 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_low_relevance(
    test_db_session,
    mock_fetcher,
    mock_gemini,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    """
    Scenario: Article is irrelevant.
    1. Score is 2 (below 7).
    2. Should NOT notify.
    3. Should NOT create log (per current implementation logic).
    """
    # Arrange
    mock_gemini.analyze_relevance.return_value = {
        "score": 2,
        "reasoning": "Not relevant",
        "notify": False,
    }

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    # Act
    await check_news_job()

    # Assert
    mock_gemini.analyze_relevance.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_not_awaited()

    # Verify no log created
    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 0
