from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlmodel import select
import logging
import os
import asyncio

from src.infrastructure.persistence.database import async_session
from src.domain.models import Monitor, NotificationLog, Setting, utc_now
from src.domain.rules import (
    filter_articles_since,
    resolve_fetch_since,
    should_trigger_notification,
)
from src.infrastructure.external.google_news_fetcher import GoogleNewsFetcher
from src.infrastructure.external.gemini_service import GeminiService
from src.infrastructure.external.slack_notifier import NotificationService

# Global scheduler instance
scheduler = AsyncIOScheduler()
is_job_running = False


async def get_config_value(key: str, default: str | None = None) -> str | None:
    async with async_session() as session:
        result = await session.exec(select(Setting).where(Setting.key == key))
        setting = result.first()
        if setting:
            return str(setting.value)

        # Check specific env var mappings
        if key == "gemini_api_key":
            return os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")

        return os.getenv(key.upper(), default)


async def check_news_job() -> None:
    global is_job_running
    if is_job_running:
        logging.warning("Job already running. Skipping overlap.")
        return

    is_job_running = True
    try:
        logging.info("Starting check_news_job...")

        # 1. Load Configurations
        gemini_key = await get_config_value("gemini_api_key")
        # Fallback to GOOGLE_API_KEY if GEMINI_API_KEY is not set
        if not gemini_key:
            gemini_key = os.getenv("GOOGLE_API_KEY")

        access_token = await get_config_value("google_access_token")
        model_name = await get_config_value("gemini_model", "gemini-2.5-flash")

        webhook_url = await get_config_value("slack_webhook_url")

        if not gemini_key and not access_token:
            logging.warning("No Gemini API Key or OAuth Token set. Skipping job.")
            return

        ai_service = GeminiService(
            api_key=gemini_key,
            access_token=access_token,
            model_name=model_name or "gemini-2.5-flash",
        )
        notification_service = NotificationService(webhook_url=webhook_url)
        news_fetcher = GoogleNewsFetcher()

        async with async_session() as session:
            statement = select(Monitor).where(Monitor.is_active)
            monitors = (await session.exec(statement)).all()

            for monitor in monitors:
                try:
                    logging.info(f"Checking monitor: {monitor.name}")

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

                        logging.info(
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

                        logging.info("Sleeping 15s to respect rate limit...")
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

                except Exception as e:
                    logging.error(f"Error checking monitor {monitor.name}: {e}")
                    monitor.last_run_status = f"Failed: {str(e)}"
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
