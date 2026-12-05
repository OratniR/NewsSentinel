import asyncio
import logging
import os

import httpx
import openai
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from dotenv import load_dotenv
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select

from src.application.prompt_service import (
    get_active_prompt_version,
    prompt_version_to_config,
)
from src.domain.models import (
    AnalysisTrace,
    DecisionStatus,
    Monitor,
    MonitorRun,
    NotificationLog,
    RunStatus,
    Setting,
    utc_now,
)
from src.domain.rules import (
    partition_articles_since,
    resolve_fetch_since,
    should_trigger_notification,
)
from src.infrastructure.external.google_news_fetcher import GoogleNewsFetcher
from src.infrastructure.external.nvidia_service import (
    DEFAULT_NVIDIA_MODEL,
    NvidiaService,
)
from src.infrastructure.external.slack_notifier import NotificationService
from src.infrastructure.persistence.database import async_session

logger = logging.getLogger(__name__)

# Global scheduler instance
scheduler = AsyncIOScheduler()
is_job_running = False


async def get_config_value(key: str, default: str | None = None) -> str | None:
    load_dotenv()
    async with async_session() as session:
        result = await session.exec(select(Setting).where(Setting.key == key))
        setting = result.first()
        if setting and setting.value:
            return str(setting.value)

        # Check specific env var mappings
        if key == "nvidia_api_key":
            return os.getenv("NVIDIA_API_KEY")

        return os.getenv(key.upper(), default)


async def check_news_job() -> None:
    global is_job_running
    if is_job_running:
        logger.warning("Job already running. Skipping overlap.")
        return

    is_job_running = True
    try:
        logger.info("Starting check_news_job...")

        # 1. Load Configurations
        nvidia_key = await get_config_value("nvidia_api_key") or os.getenv(
            "NVIDIA_API_KEY"
        )
        model_name = await get_config_value("nvidia_model", DEFAULT_NVIDIA_MODEL)

        webhook_url = await get_config_value("slack_webhook_url")

        if not nvidia_key:
            logger.warning("No NVIDIA API Key set. Skipping job.")
            return

        ai_service = NvidiaService(
            api_key=nvidia_key,
            model_name=model_name or DEFAULT_NVIDIA_MODEL,
        )
        notification_service = NotificationService(webhook_url=webhook_url)
        news_fetcher = GoogleNewsFetcher()

        async with async_session() as session:
            active_prompt = await get_active_prompt_version(session)
            prompt_config = prompt_version_to_config(active_prompt)

            statement = select(Monitor).where(Monitor.is_active)
            monitors = (await session.exec(statement)).all()

            for monitor in monitors:
                if monitor.id is None:
                    continue

                run_started_at = utc_now()
                # Strictly derive since_at from Monitor.last_run_at so failed runs recover
                since = resolve_fetch_since(monitor.last_run_at, run_started_at)
                effective_query = news_fetcher.build_effective_query(
                    monitor.rss_query, since=since, now=run_started_at
                )

                monitor_run = MonitorRun(
                    monitor_id=monitor.id,
                    started_at=run_started_at,
                    since_at=since,
                    effective_query=effective_query,
                    status=RunStatus.RUNNING,
                )
                session.add(monitor_run)
                await session.flush()

                try:
                    logger.info(
                        "Checking monitor '%s' (since=%s, prompt=%s)",
                        monitor.name,
                        since.isoformat(),
                        active_prompt.name,
                    )

                    articles = await news_fetcher.fetch(monitor.rss_query, since=since)
                    fresh_articles, older_articles = partition_articles_since(
                        articles, since
                    )
                    older_count = len(older_articles)

                    for skipped in older_articles:
                        session.add(
                            AnalysisTrace(
                                run_id=monitor_run.id,
                                monitor_id=monitor.id,
                                prompt_version_id=active_prompt.id,
                                prompt_version_name=active_prompt.name,
                                article_url=skipped.article.get("link", ""),
                                article_title=skipped.article.get("title", ""),
                                article_source=skipped.article.get("source", ""),
                                article_summary=skipped.article.get("summary", ""),
                                published_at=skipped.published_at,
                                hypothesis_snapshot=monitor.hypothesis,
                                min_score_snapshot=monitor.min_score,
                                decision_status=DecisionStatus.SKIPPED_OLDER,
                            )
                        )

                    analyzed_count = 0
                    relevant_count = 0
                    notified_count = 0
                    duplicate_count = 0
                    cap_skipped_count = 0

                    for dated_article in fresh_articles:
                        article = dated_article.article

                        if analyzed_count >= 10:
                            cap_skipped_count += 1
                            session.add(
                                AnalysisTrace(
                                    run_id=monitor_run.id,
                                    monitor_id=monitor.id,
                                    prompt_version_id=active_prompt.id,
                                    prompt_version_name=active_prompt.name,
                                    article_url=article.get("link", ""),
                                    article_title=article.get("title", ""),
                                    article_source=article.get("source", ""),
                                    article_summary=article.get("summary", ""),
                                    published_at=dated_article.published_at,
                                    hypothesis_snapshot=monitor.hypothesis,
                                    min_score_snapshot=monitor.min_score,
                                    decision_status=DecisionStatus.SKIPPED_CAP,
                                )
                            )
                            continue

                        existing_stmt = select(NotificationLog).where(
                            NotificationLog.monitor_id == monitor.id,
                            NotificationLog.article_url == article["link"],
                        )
                        existing = (await session.exec(existing_stmt)).first()

                        if existing:
                            duplicate_count += 1
                            session.add(
                                AnalysisTrace(
                                    run_id=monitor_run.id,
                                    monitor_id=monitor.id,
                                    prompt_version_id=active_prompt.id,
                                    prompt_version_name=active_prompt.name,
                                    article_url=article.get("link", ""),
                                    article_title=article.get("title", ""),
                                    article_source=article.get("source", ""),
                                    article_summary=article.get("summary", ""),
                                    published_at=dated_article.published_at,
                                    hypothesis_snapshot=monitor.hypothesis,
                                    min_score_snapshot=monitor.min_score,
                                    decision_status=DecisionStatus.SKIPPED_DUPLICATE,
                                )
                            )
                            continue

                        analyzed_count += 1
                        result = await ai_service.analyze_relevance_detailed(
                            monitor.hypothesis,
                            article,
                            prompt_config=prompt_config,
                            min_score=monitor.min_score,
                        )
                        analysis_dict = result.to_summary_dict()

                        decision_notify = (
                            should_trigger_notification(
                                analysis_dict, monitor.min_score
                            )
                            if result.parse_ok
                            else False
                        )

                        slack_sent = False
                        if decision_notify:
                            slack_sent = bool(
                                await notification_service.send_slack_notification(
                                    article, analysis_dict, monitor.name
                                )
                            )
                            relevant_count += 1
                            if slack_sent:
                                notified_count += 1
                            log_entry = NotificationLog(
                                monitor_id=monitor.id,
                                article_url=article["link"],
                                title=article["title"],
                                relevance_score=result.score,
                                reasoning=result.reasoning,
                                published_at=dated_article.published_at,
                            )
                            session.add(log_entry)

                        session.add(
                            AnalysisTrace(
                                run_id=monitor_run.id,
                                monitor_id=monitor.id,
                                prompt_version_id=active_prompt.id,
                                prompt_version_name=active_prompt.name,
                                article_url=article.get("link", ""),
                                article_title=article.get("title", ""),
                                article_source=article.get("source", ""),
                                article_summary=article.get("summary", ""),
                                published_at=dated_article.published_at,
                                hypothesis_snapshot=monitor.hypothesis,
                                min_score_snapshot=monitor.min_score,
                                model_name=result.model_name,
                                rendered_prompt_hash=result.rendered_prompt_hash,
                                decision_status=(
                                    DecisionStatus.ANALYZED
                                    if result.parse_ok
                                    else DecisionStatus.ANALYSIS_ERROR
                                ),
                                score=result.score if result.parse_ok else None,
                                reasoning=result.reasoning,
                                model_notify=result.notify if result.parse_ok else None,
                                decision_notify=decision_notify,
                                notified=slack_sent,
                                parse_ok=result.parse_ok,
                                error_message=result.error_message,
                                raw_response=result.raw_response,
                                thinking_content=result.thinking_content,
                                latency_ms=result.latency_ms,
                            )
                        )

                        logger.info(
                            "Analyzed '%s' | score=%s/%d model_notify=%s slack_sent=%s latency=%dms | %s",
                            article["title"],
                            result.score if result.parse_ok else "ERR",
                            monitor.min_score,
                            result.notify if result.parse_ok else None,
                            slack_sent,
                            result.latency_ms,
                            result.reasoning,
                        )

                        logger.info("Sleeping 15s to respect rate limit...")
                        await asyncio.sleep(15)

                    monitor_run.completed_at = utc_now()
                    monitor_run.fetched_count = len(articles)
                    monitor_run.fresh_count = len(fresh_articles)
                    monitor_run.analyzed_count = analyzed_count
                    monitor_run.notified_count = notified_count
                    monitor_run.skipped_older_count = older_count
                    monitor_run.skipped_duplicate_count = duplicate_count
                    monitor_run.skipped_cap_count = cap_skipped_count
                    monitor_run.status = RunStatus.SUCCESS
                    session.add(monitor_run)

                    monitor.last_run_at = run_started_at
                    monitor.last_run_status = (
                        f"Success. Found {len(articles)} articles, "
                        f"{len(fresh_articles)} since last run, "
                        f"{relevant_count} new relevant. "
                        f"(Skipped {older_count} older, {duplicate_count} dupes, "
                        f"Threshold: {monitor.min_score})"
                    )
                    session.add(monitor)
                    await session.commit()
                    logger.info(
                        "Finished monitor '%s': fetched=%d fresh=%d analyzed=%d relevant=%d slack_sent=%d skipped(older=%d, dupe=%d, cap=%d)",
                        monitor.name,
                        len(articles),
                        len(fresh_articles),
                        analyzed_count,
                        relevant_count,
                        notified_count,
                        older_count,
                        duplicate_count,
                        cap_skipped_count,
                    )

                except (
                    SQLAlchemyError,
                    httpx.HTTPError,
                    openai.OpenAIError,
                    OSError,
                    RuntimeError,
                    ValueError,
                ) as e:
                    logger.error(f"Error checking monitor {monitor.name}: {e}")
                    if isinstance(e, SQLAlchemyError):
                        await session.rollback()
                        refreshed_monitor = await session.get(Monitor, monitor.id)
                        if refreshed_monitor is not None:
                            refreshed_monitor.last_run_status = f"Failed: {e!s}"
                            session.add(refreshed_monitor)
                            await session.commit()
                    else:
                        monitor_run.completed_at = utc_now()
                        monitor_run.status = RunStatus.FAILED
                        monitor_run.error_message = str(e)
                        session.add(monitor_run)
                        monitor.last_run_status = f"Failed: {e!s}"
                        session.add(monitor)
                        await session.commit()
    finally:
        is_job_running = False


def start_scheduler() -> None:
    if not scheduler.running:
        scheduler.add_job(
            check_news_job,
            IntervalTrigger(minutes=60),
            id="news_check",
            replace_existing=True,
        )
        scheduler.start()
