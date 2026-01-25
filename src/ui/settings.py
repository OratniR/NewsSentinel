from nicegui import ui
from sqlmodel import select
from ..models import Setting
from ..database import async_session
from .layout import frame


def settings_page():
    gemini_key_input = (
        ui.input("Gemini API Key").classes("w-full").props('type="password"')
    )
    slack_webhook_input = (
        ui.input("Slack Webhook URL").classes("w-full").props('type="password"')
    )

    async def load_settings():
        async with async_session() as session:
            # Gemini Key
            result = await session.exec(
                select(Setting).where(Setting.key == "gemini_api_key")
            )
            s1 = result.first()
            if s1:
                gemini_key_input.value = s1.value

            # Slack Webhook
            result = await session.exec(
                select(Setting).where(Setting.key == "slack_webhook_url")
            )
            s2 = result.first()
            if s2:
                slack_webhook_input.value = s2.value

    async def save_settings():
        async with async_session() as session:
            # Upsert logic (simplistic)
            for key, val in [
                ("gemini_api_key", gemini_key_input.value),
                ("slack_webhook_url", slack_webhook_input.value),
            ]:
                if not val:
                    continue

                existing = await session.get(Setting, key)
                if existing:
                    existing.value = val
                    session.add(existing)
                else:
                    session.add(Setting(key=key, value=val))

            await session.commit()
            ui.notify("Settings Saved!", type="positive")

    with frame("Settings"):
        with ui.card().classes("w-full max-w-2xl mx-auto p-6"):
            ui.label("Configuration").classes("text-xl font-bold mb-4")

            gemini_key_input
            slack_webhook_input

            ui.button(
                "Save Configuration", on_click=save_settings, icon="save"
            ).classes("mt-4")

    ui.timer(0.1, load_settings, once=True)
