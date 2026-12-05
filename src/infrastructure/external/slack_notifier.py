import logging
from typing import Any, Dict

import httpx

logger = logging.getLogger(__name__)


class NotificationService:
    def __init__(self, webhook_url: str | None = None) -> None:
        self.webhook_url = webhook_url

    async def send_slack_notification(
        self, article: Dict[str, Any], relevance: Dict[str, Any], monitor_name: str
    ) -> bool:
        if not self.webhook_url:
            logger.warning("No Slack Webhook URL provided. Skipping notification.")
            return False

        payload = {
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"🚨 {monitor_name}: High Relevance News ({relevance.get('score')}/10)",
                    },
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*<{article.get('link')}|{article.get('title')}>*\nSource: {article.get('source')} | Published: {article.get('published')}",
                    },
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*Reasoning:*\n{relevance.get('reasoning')}",
                    },
                },
                {"type": "divider"},
            ]
        }

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(self.webhook_url, json=payload)
                response.raise_for_status()
                return True
            except httpx.HTTPError as e:
                logger.error(f"Failed to send Slack notification: {e}")
                return False

    async def send_test_message(self) -> tuple[bool, str]:
        if not self.webhook_url:
            return False, "No Webhook URL set"

        payload = {
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": "✅ NewsSentinel: Webhook Test",
                    },
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": "This is a test notification. If you see this, your Slack integration is working perfectly! 🚀",
                    },
                },
            ]
        }

        async with httpx.AsyncClient() as client:
            try:
                response = await client.post(self.webhook_url, json=payload)
                response.raise_for_status()
                return True, "Test sent successfully"
            except httpx.HTTPError as e:
                return False, f"Failed: {e!s}"
