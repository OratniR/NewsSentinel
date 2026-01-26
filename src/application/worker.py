from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlmodel import select
from datetime import datetime, timezone
import logging
import os
import asyncio

from src.infrastructure.persistence.database import async_session
from src.domain.models import Monitor, NotificationLog, Setting
from src.domain.rules import should_trigger_notification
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
            # 2. Get Active Monitors
            statement = select(Monitor).where(Monitor.is_active)
            monitors = (await session.exec(statement)).all()

            for monitor in monitors:
                try:
                    logging.info(f"Checking monitor: {monitor.name}")

                    # 3. Fetch News
                    articles = await news_fetcher.fetch(monitor.rss_query)

                    new_logs = []
                    relevant_count = 0
                    duplicate_count = 0

                    for article in articles[:10]:  # Limit to top 10 to save API calls
                        # 4. Dedup
                        # Check if URL exists in logs for this monitor
                        # Note: strict URL matching.
                        existing_stmt = select(NotificationLog).where(
                            NotificationLog.monitor_id == monitor.id,
                            NotificationLog.article_url == article["link"],
                        )
                        existing = (await session.exec(existing_stmt)).first()

                        if existing:
                            duplicate_count += 1
                            continue

                        # 5. Analyze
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

                        # 6. Notify & Log

                        if should_notify:
                            await notification_service.send_slack_notification(
                                article, analysis, monitor.name
                            )
                            relevant_count += 1

                        # Log it regardless of relevance to avoid re-checking?
                        # Spec says "Dedup: notification_logs を確認".
                        # If we only log *sent* notifications, we might re-analyze irrelevant news.
                        # Good practice: Log everything we analyzed to avoid re-burning tokens.
                        # But the spec table calls it `notification_logs`.
                        # I will log it if score >= 4 (tangentially related) OR if notify is true.
                        # Or maybe I should just log everything to be safe?
                        # Let's log if it's new, but maybe with a flag?
                        # The table doesn't have a "sent" flag, it implies `notification_logs` IS the log of sent notifications.
                        # "Log: DBに通知履歴を保存" -> "Save notification history to DB".
                        # If I don't save irrelevant ones, I will re-fetch and re-analyze them next time if they are still in RSS.
                        # I should probably store "last_checked_url" or just log everything but only notify high scores.
                        # I'll log everything for dedup purposes, but maybe distinction is needed.
                        # For now, to stick to "NotificationLog", I'll assume it stores what was notified.
                        # To avoid re-analyzing, I might need a `processed_articles` table or just rely on `published` date if I implemented that.
                        # Or, I just accept re-analyzing top RSS items is cheap enough with Flash?
                        # No, re-analyzing is bad. I will log everything but only `sent_at` if notified?
                        # The schema has `sent_at` (mapped to `created_at` in my model).
                        # I'll stick to: Only log what is Notified.
                        # Problem: Re-analysis.
                        # Fix: I'll accept re-analysis for now as MVP. RSS feeds rotate quickly.
                        # Wait, duplicate notifications are annoying.
                        # "Deduplication: notification_logs を確認し、すでに通知済みのURLはスキップ。"
                        # This implies we ONLY dedup against *notified* items.
                        # So if I analyzed it once and it was Score 2, I might analyze it again next hour.
                        # If it's still Score 2, I won't notify. So no spam. Just wasted tokens.
                        # Acceptable for MVP.

                        if should_notify:
                            log_entry = NotificationLog(
                                monitor_id=monitor.id,
                                article_url=article["link"],
                                title=article["title"],
                                relevance_score=score,
                                reasoning=reasoning,
                                published_at=None,  # parsing string date is annoying, skip for now or use utils
                            )
                            session.add(log_entry)
                            new_logs.append(log_entry)

                        # Rate Limit Protection (Free Tier: 5 RPM)
                        # Sleep 15s between requests to stay safe.
                        # This blocks only this background job, not the main thread.
                        logging.info("Sleeping 15s to respect rate limit...")
                        await asyncio.sleep(15)

                    monitor.last_run_at = datetime.now(timezone.utc)
                    monitor.last_run_status = f"Success. Found {len(articles)} articles, {relevant_count} new relevant. (Skipped {duplicate_count} dupes, Threshold: {monitor.min_score})"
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
