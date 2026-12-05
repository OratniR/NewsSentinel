import logging
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.application.eval_service import (
    cleanup_stale_running_jobs,
    get_feedback_button_context,
    get_online_metrics,
    submit_feedback,
)
from src.application.prompt_service import ensure_default_prompt_version
from src.application.worker import check_news_job
from src.domain.models import (
    AnalysisTrace,
    DecisionStatus,
    EvalRun,
    EvalStatus,
    Monitor,
    MonitorRun,
    NotificationLog,
    RunStatus,
    Setting,
)
from src.domain.ports import AnalysisResult
from src.domain.rules import ensure_utc
from src.infrastructure.logging_config import configure_logging
from src.infrastructure.persistence.database import attach_sqlite_foreign_keys

FIXED_NOW = datetime(2026, 1, 25, 12, 0, 0, tzinfo=timezone.utc)


def _rfc2822(dt: datetime) -> str:
    return format_datetime(ensure_utc(dt), usegmt=True)


def _make_analysis_result(
    *,
    score: int = 8,
    reasoning: str = "Relevant",
    notify: bool = True,
    parse_ok: bool = True,
    error_message: str | None = None,
) -> AnalysisResult:
    return AnalysisResult(
        score=score,
        reasoning=reasoning,
        notify=notify,
        parse_ok=parse_ok,
        raw_response=f'{{"score": {score}, "reasoning": "{reasoning}", "notify": {str(notify).lower()}}}'
        if parse_ok
        else "invalid raw",
        thinking_content="step-by-step thinking",
        rendered_prompt_hash="a" * 64,
        model_name="nvidia/nemotron-3.5-lightning-30b-a3b",
        temperature=0.2,
        top_p=0.95,
        latency_ms=123,
        error_message=error_message,
    )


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
    """Creates an in-memory SQLite DB with FK enforcement and yields an async session."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    attach_sqlite_foreign_keys(engine)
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
        mock_instance.build_effective_query.side_effect = (
            lambda q, since=None, now=None: f"{q} when:25h" if since else q
        )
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
        mock_instance.analyze_relevance_detailed = AsyncMock(
            return_value=_make_analysis_result(
                score=8, reasoning="Relevant", notify=True
            )
        )
        yield mock_instance


@pytest.fixture
def mock_notifier():
    with patch(
        "src.application.worker.NotificationService", autospec=True
    ) as MockClass:
        mock_instance = MockClass.return_value
        mock_instance.send_slack_notification = AsyncMock(return_value=True)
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
    mock_nvidia.analyze_relevance_detailed.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_awaited_once()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert logs[0].title == "Test News"
    assert logs[0].relevance_score == 8
    assert ensure_utc(logs[0].published_at) == fixed_utc_now - timedelta(minutes=15)

    runs = (await test_db_session.exec(select(MonitorRun))).all()
    assert len(runs) == 1
    assert runs[0].status == RunStatus.SUCCESS
    assert runs[0].fetched_count == 1
    assert runs[0].fresh_count == 1
    assert runs[0].analyzed_count == 1
    assert runs[0].notified_count == 1

    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 1
    assert traces[0].decision_status == DecisionStatus.ANALYZED
    assert traces[0].score == 8
    assert traces[0].model_notify is True
    assert traces[0].decision_notify is True
    assert traces[0].notified is True
    assert traces[0].thinking_content == "step-by-step thinking"
    assert traces[0].prompt_version_name == "v1-default"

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
    mock_nvidia.analyze_relevance_detailed.assert_not_awaited()
    mock_notifier.send_slack_notification.assert_not_awaited()

    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 1
    assert traces[0].decision_status == DecisionStatus.SKIPPED_DUPLICATE
    assert get_feedback_button_context(traces[0]) is None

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
    mock_nvidia.analyze_relevance_detailed.return_value = _make_analysis_result(
        score=2, reasoning="Not relevant", notify=False
    )

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_nvidia.analyze_relevance_detailed.assert_awaited_once()
    mock_notifier.send_slack_notification.assert_not_awaited()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 0

    # Low-relevance judgment is still persisted in AnalysisTrace for inspection & eval
    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 1
    assert traces[0].decision_status == DecisionStatus.ANALYZED
    assert traces[0].score == 2
    assert traces[0].model_notify is False
    assert traces[0].notified is False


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
    previous_run_utc = datetime(2026, 1, 25, 11, 0, 0, tzinfo=timezone.utc)
    active_monitor.last_run_at = previous_run_utc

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
    mock_nvidia.analyze_relevance_detailed.assert_awaited_once()
    analyzed_article = mock_nvidia.analyze_relevance_detailed.await_args.args[1]
    assert analyzed_article["title"] == "Fresh Article"

    mock_notifier.send_slack_notification.assert_awaited_once()

    logs = (await test_db_session.exec(select(NotificationLog))).all()
    assert len(logs) == 1
    assert logs[0].title == "Fresh Article"
    assert ensure_utc(logs[0].published_at) == newer_time

    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 3
    skipped_older = [
        t for t in traces if t.decision_status == DecisionStatus.SKIPPED_OLDER
    ]
    assert len(skipped_older) == 2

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
    mock_nvidia.analyze_relevance_detailed.assert_awaited_once()
    assert (
        mock_nvidia.analyze_relevance_detailed.await_args.args[1]["title"]
        == "Recent News"
    )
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

    mock_nvidia.analyze_relevance_detailed.assert_awaited_once()
    assert (
        mock_nvidia.analyze_relevance_detailed.await_args.args[1]["title"]
        == "Valid Fresh"
    )
    mock_notifier.send_slack_notification.assert_awaited_once()

    await test_db_session.refresh(active_monitor)
    assert "Found 4 articles" in active_monitor.last_run_status
    assert "1 since last run" in active_monitor.last_run_status
    assert "Skipped 3 older, 0 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_check_news_job_does_not_advance_last_run_at_on_error_and_recovers(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    previous_run_utc = datetime(2026, 1, 25, 9, 0, 0, tzinfo=timezone.utc)
    active_monitor.last_run_at = previous_run_utc
    mock_fetcher.fetch.side_effect = RuntimeError("RSS unavailable")

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_nvidia.analyze_relevance_detailed.assert_not_awaited()
    mock_notifier.send_slack_notification.assert_not_awaited()

    await test_db_session.refresh(active_monitor)
    assert ensure_utc(active_monitor.last_run_at) == previous_run_utc
    assert active_monitor.last_run_status.startswith("Failed:")

    runs = (await test_db_session.exec(select(MonitorRun))).all()
    assert len(runs) == 1
    assert runs[0].status == RunStatus.FAILED
    assert runs[0].error_message == "RSS unavailable"

    # Next run must still use Monitor.last_run_at (previous_run_utc), NOT failed MonitorRun.started_at
    mock_fetcher.fetch.side_effect = None
    mock_fetcher.fetch.return_value = []
    await check_news_job()
    assert mock_fetcher.fetch.await_args_list[-1].kwargs["since"] == previous_run_utc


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

    assert mock_nvidia.analyze_relevance_detailed.await_count == 10
    analyzed_titles = [
        call.args[1]["title"]
        for call in mock_nvidia.analyze_relevance_detailed.await_args_list
    ]
    assert analyzed_titles == [f"Article {i}" for i in range(2, 12)]

    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 12
    assert (
        len([t for t in traces if t.decision_status == DecisionStatus.SKIPPED_CAP]) == 1
    )
    assert (
        len(
            [t for t in traces if t.decision_status == DecisionStatus.SKIPPED_DUPLICATE]
        )
        == 1
    )
    assert (
        len([t for t in traces if t.decision_status == DecisionStatus.ANALYZED]) == 10
    )

    runs = (await test_db_session.exec(select(MonitorRun))).all()
    assert runs[0].skipped_cap_count == 1

    await test_db_session.refresh(active_monitor)
    assert "Found 12 articles" in active_monitor.last_run_status
    assert "12 since last run" in active_monitor.last_run_status
    assert "Skipped 0 older, 1 dupes" in active_monitor.last_run_status


@pytest.mark.asyncio
async def test_feedback_context_uses_model_notify(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    """When LLM returns model_notify=True but Slack delivery fails (notified=False),
    feedback button context and online eval must still classify against model_notify=True.
    """
    mock_notifier.send_slack_notification = AsyncMock(return_value=False)

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 1
    trace = traces[0]
    assert trace.model_notify is True
    assert trace.decision_notify is True
    assert trace.notified is False

    # Button context must still reflect model_notify=True (TP / FP), NOT TN / FN
    ctx = get_feedback_button_context(trace)
    assert ctx is not None
    assert ctx.positive_expected_notify is True
    assert "TP" in ctx.positive_label
    assert ctx.negative_expected_notify is False
    assert "FP" in ctx.negative_label

    # Submitting negative feedback (FP) must record expected_notify=False and count as FP
    await submit_feedback(
        test_db_session,
        trace.id,
        expected_notify=ctx.negative_expected_notify,
        expected_score=2,
        ideal_reasoning="Not relevant to hypothesis",
    )
    metrics = await get_online_metrics(test_db_session, monitor_id=active_monitor.id)
    assert metrics.fp == 1
    assert metrics.fn == 0
    assert metrics.tp == 0
    assert metrics.tn == 0
    assert metrics.score_mae == pytest.approx(6.0)
    assert metrics.score_mae_count == 1


@pytest.mark.asyncio
async def test_worker_records_analysis_error_on_invalid_parse(
    test_db_session,
    fixed_utc_now,
    mock_fetcher,
    mock_nvidia,
    mock_notifier,
    active_monitor,
    dummy_settings,
    patch_worker_session,
):
    mock_nvidia.analyze_relevance_detailed.return_value = _make_analysis_result(
        score=0,
        reasoning="AI response invalid (score out of range: 15)",
        notify=False,
        parse_ok=False,
        error_message="score out of range: 15",
    )

    test_db_session.add(active_monitor)
    for s in dummy_settings:
        test_db_session.add(s)
    await test_db_session.commit()

    await check_news_job()

    mock_notifier.send_slack_notification.assert_not_awaited()
    traces = (await test_db_session.exec(select(AnalysisTrace))).all()
    assert len(traces) == 1
    assert traces[0].decision_status == DecisionStatus.ANALYSIS_ERROR
    assert traces[0].parse_ok is False
    assert traces[0].score is None
    assert traces[0].model_notify is None
    assert traces[0].error_message == "score out of range: 15"


@pytest.mark.asyncio
async def test_stale_running_cleanup(test_db_session):
    prompt = await ensure_default_prompt_version(test_db_session)
    monitor = Monitor(
        name="M",
        rss_query="q",
        hypothesis="h",
    )
    test_db_session.add(monitor)
    await test_db_session.commit()
    await test_db_session.refresh(monitor)

    stale_run = MonitorRun(
        monitor_id=monitor.id,
        started_at=FIXED_NOW - timedelta(minutes=45),
        since_at=FIXED_NOW - timedelta(hours=2),
        effective_query="q when:2h",
        status=RunStatus.RUNNING,
    )
    fresh_run = MonitorRun(
        monitor_id=monitor.id,
        started_at=FIXED_NOW - timedelta(minutes=5),
        since_at=FIXED_NOW - timedelta(hours=1),
        effective_query="q when:2h",
        status=RunStatus.RUNNING,
    )
    stale_eval = EvalRun(
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        model_name="m",
        status=EvalStatus.RUNNING,
        created_at=FIXED_NOW - timedelta(minutes=40),
    )
    fresh_eval = EvalRun(
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        model_name="m",
        status=EvalStatus.RUNNING,
        created_at=FIXED_NOW - timedelta(minutes=2),
    )
    test_db_session.add_all([stale_run, fresh_run, stale_eval, fresh_eval])
    await test_db_session.commit()

    cleaned_runs, cleaned_evals = await cleanup_stale_running_jobs(
        test_db_session, stale_after_minutes=30, now=FIXED_NOW
    )
    assert cleaned_runs == 1
    assert cleaned_evals == 1

    await test_db_session.refresh(stale_run)
    await test_db_session.refresh(fresh_run)
    await test_db_session.refresh(stale_eval)
    await test_db_session.refresh(fresh_eval)

    assert stale_run.status == RunStatus.FAILED
    assert stale_run.error_message == "Interrupted by process restart"
    assert fresh_run.status == RunStatus.RUNNING
    assert stale_eval.status == EvalStatus.FAILED
    assert fresh_eval.status == EvalStatus.RUNNING


def test_logging_config_idempotent():
    root = logging.getLogger()
    before_count = len(root.handlers)
    level_info = configure_logging("INFO")
    after_first = len(root.handlers)
    level_debug = configure_logging("DEBUG")
    after_second = len(root.handlers)

    assert level_info == logging.INFO
    assert level_debug == logging.DEBUG
    assert after_first >= max(1, before_count)
    assert after_second == after_first
