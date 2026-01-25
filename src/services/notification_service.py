import httpx
import logging
import json
from typing import Dict, Any


class NotificationService:
    def __init__(self, webhook_url: str = None):
        self.webhook_url = webhook_url

    async def send_slack_notification(
        self, article: Dict[str, Any], relevance: Dict[str, Any], monitor_name: str
    ):
        if not self.webhook_url:
            logging.warning("No Slack Webhook URL provided. Skipping notification.")
            return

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
            except Exception as e:
                logging.error(f"Failed to send Slack notification: {e}")
