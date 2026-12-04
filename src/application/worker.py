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

from src.domain.models import Monitor, NotificationLog, Setting, utc_now
from src.domain.rules import (
    filter_articles_since,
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
            statement = select(Monitor).where(Monitor.is_active)
            monitors = (await session.exec(statement)).all()

            for monitor in monitors:
                try:
                    logger.info(f"Checking monitor: {monitor.name}")

                    run_started_at = utc_now()
                    since = resolve_fetch_since(monitor.last_run_at, run_started_at)
                    articles = await news_fetcher.fetch(monitor.rss_query, since=since)
                    fresh_articles, older_count = filter_articles_since(articles, since)

                    analyzed_count = 0
                    relevant_count = 0
                    duplicate_count = 0

                    for dated_article in fresh_articles:
                        if analyzed_count >= 10:
                            break

                        article = dated_article.article
                        existing_stmt = select(NotificationLog).where(
                            NotificationLog.monitor_id == monitor.id,
                            NotificationLog.article_url == article["link"],
                        )
                        existing = (await session.exec(existing_stmt)).first()

                        if existing:
                            duplicate_count += 1
                            continue

                        analyzed_count += 1
                        analysis = await ai_service.analyze_relevance(
                            monitor.hypothesis, article
                        )

                        score = analysis.get("score", 0)
                        reasoning = analysis.get("reasoning", "No reasoning provided")

                        logger.info(
                            f"Analyzed '{article['title']}' - Score: {score}/{monitor.min_score}"
                        )

                        should_notify = should_trigger_notification(
                            analysis, monitor.min_score
                        )

                        if should_notify:
                            await notification_service.send_slack_notification(
                                article, analysis, monitor.name
                            )
                            relevant_count += 1
                            log_entry = NotificationLog(
                                monitor_id=monitor.id,
                                article_url=article["link"],
                                title=article["title"],
                                relevance_score=score,
                                reasoning=reasoning,
                                published_at=dated_article.published_at,
                            )
                            session.add(log_entry)

                        logger.info("Sleeping 15s to respect rate limit...")
                        await asyncio.sleep(15)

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

                except (
                    SQLAlchemyError,
                    httpx.HTTPError,
                    openai.OpenAIError,
                    OSError,
                    RuntimeError,
                    ValueError,
                ) as e:
                    logger.error(f"Error checking monitor {monitor.name}: {e}")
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
