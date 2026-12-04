from nicegui import ui
from sqlmodel import select

from src.domain.models import Setting
from src.infrastructure.external.nvidia_service import DEFAULT_NVIDIA_MODEL
from src.infrastructure.external.slack_notifier import NotificationService
from src.infrastructure.persistence.database import async_session

from .layout import frame


def settings_page() -> None:
    # UI Elements
    nvidia_key_input = (
        ui.input("NVIDIA API Key").classes("w-full").props('type="password"')
    )

    slack_webhook_input = (
        ui.input("Slack Webhook URL").classes("w-full").props('type="password"')
    )

    # Model Selection
    model_select = ui.select(
        options=[DEFAULT_NVIDIA_MODEL],
        label="NVIDIA Model",
    ).classes("w-full")

    async def load_settings() -> None:
        async with async_session() as session:
            # Helper
            async def get_val(k: str) -> str | None:
                r = await session.exec(select(Setting).where(Setting.key == k))
                s = r.first()
                return s.value if s else None

            nvidia_key_input.value = await get_val("nvidia_api_key")
            slack_webhook_input.value = await get_val("slack_webhook_url")
            model_select.value = await get_val("nvidia_model") or DEFAULT_NVIDIA_MODEL

    async def save_settings() -> None:
        async with async_session() as session:
            # Upsert
            settings_map = {
                "nvidia_api_key": nvidia_key_input.value,
                "slack_webhook_url": slack_webhook_input.value,
                "nvidia_model": model_select.value,
            }

            for key, val in settings_map.items():
                if val is None:
                    continue

                existing = await session.get(Setting, key)
                if existing:
                    existing.value = val
                    session.add(existing)
                else:
                    session.add(Setting(key=key, value=val))

            await session.commit()
            ui.notify("Settings Saved!", type="positive")

    async def test_webhook() -> None:
        url = slack_webhook_input.value
        if not url:
            ui.notify("Please enter/save a Webhook URL first", type="warning")
            return

        notifier = NotificationService(webhook_url=url)
        success, msg = await notifier.send_test_message()
        if success:
            ui.notify(msg, type="positive")
        else:
            ui.notify(msg, type="negative")

    with frame("Settings"):
        with ui.column().classes("w-full max-w-2xl mx-auto"):
            ui.label("Configuration").classes("text-2xl font-bold mb-6")

            # General Settings
            with ui.card().classes("w-full p-4 mb-4"):
                ui.label("General").classes("text-lg font-bold mb-2")
                slack_webhook_input
                model_select

            with ui.card().classes("w-full p-4 mb-4"):
                ui.label("Authentication").classes("text-lg font-bold mb-2")
                ui.label("Recommended: Use .env file for security.").classes(
                    "text-sm text-green-400 mb-2 font-bold"
                )
                ui.label(
                    "If NVIDIA_API_KEY is set in .env, you can leave this empty."
                ).classes("text-sm text-gray-400 mb-2")
                nvidia_key_input

            ui.button(
                "Save Configuration", on_click=save_settings, icon="save"
            ).classes("mt-8 w-full")

            with ui.row().classes("w-full justify-center mt-4"):
                ui.button(
                    "Test Slack Webhook",
                    on_click=test_webhook,
                    icon="send",
                    color="secondary",
                ).props("outline")

    ui.timer(0.1, load_settings, once=True)
