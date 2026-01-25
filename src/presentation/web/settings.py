from nicegui import ui, app
from sqlmodel import select
from ..domain.models import Setting
from ..infrastructure.persistence.database import async_session
from .layout import frame
from ..infrastructure.external.auth_service import oauth, register_oauth
from ..infrastructure.external.notification_service import NotificationService


def settings_page():
    # UI Elements
    api_key_card = ui.card().classes("w-full p-4 mb-4")
    oauth_card = ui.card().classes("w-full p-4 mb-4")

    gemini_key_input = (
        ui.input("Gemini API Key (Option 1)").classes("w-full").props('type="password"')
    )

    client_id_input = ui.input("Google Client ID (Option 2: OAuth)").classes("w-full")
    client_secret_input = (
        ui.input("Google Client Secret").classes("w-full").props('type="password"')
    )

    slack_webhook_input = (
        ui.input("Slack Webhook URL").classes("w-full").props('type="password"')
    )

    # Model Selection
    model_select = ui.select(
        options=[
            "gemini-3-pro-preview",
            "gemini-3-flash-preview",
            "gemini-2.5-flash",
            "gemini-2.0-flash",
            "gemini-flash-latest",
        ],
        label="Gemini Model",
    ).classes("w-full")

    async def load_settings():
        async with async_session() as session:
            # Helper
            async def get_val(k):
                r = await session.exec(select(Setting).where(Setting.key == k))
                s = r.first()
                return s.value if s else None

            gemini_key_input.value = await get_val("gemini_api_key")
            client_id_input.value = await get_val("google_client_id")
            client_secret_input.value = await get_val("google_client_secret")
            slack_webhook_input.value = await get_val("slack_webhook_url")
            model_select.value = await get_val("gemini_model") or "gemini-2.5-flash"

    async def save_settings():
        async with async_session() as session:
            # Upsert
            settings_map = {
                "gemini_api_key": gemini_key_input.value,
                "google_client_id": client_id_input.value,
                "google_client_secret": client_secret_input.value,
                "slack_webhook_url": slack_webhook_input.value,
                "gemini_model": model_select.value,
            }

            for key, val in settings_map.items():
                if val is None:
                    continue  # Allow empty strings to clear? Maybe.

                existing = await session.get(Setting, key)
                if existing:
                    existing.value = val
                    session.add(existing)
                else:
                    session.add(Setting(key=key, value=val))

            await session.commit()

            # Re-register OAuth if credentials changed
            if client_id_input.value and client_secret_input.value:
                await register_oauth()

            ui.notify("Settings Saved!", type="positive")

    async def login_google():
        # Trigger the OAuth flow
        # We need to redirect to /login which is handled by FastAPI
        ui.navigate.to("/login")

    async def test_webhook():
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

            # Authentication Options
            ui.label("Authentication (Choose One)").classes(
                "text-lg font-bold mt-4 mb-2"
            )

            with ui.tabs().classes("w-full") as tabs:
                key_tab = ui.tab("API Key")
                oauth_tab = ui.tab("Google OAuth")

            with ui.tab_panels(tabs, value=key_tab).classes("w-full"):
                with ui.tab_panel(key_tab):
                    ui.label("Recommended: Use .env file for security.").classes(
                        "text-sm text-green-400 mb-2 font-bold"
                    )
                    ui.label(
                        "If GOOGLE_API_KEY is set in .env, you can leave this empty."
                    ).classes("text-sm text-gray-400 mb-2")
                    gemini_key_input

                with ui.tab_panel(oauth_tab):
                    ui.label("Secure setup. Requires GCP Client ID.").classes(
                        "text-sm text-gray-400 mb-2"
                    )
                    client_id_input
                    client_secret_input
                    ui.button(
                        "Sign in with Google", on_click=login_google, icon="login"
                    ).classes("mt-4 bg-red-600")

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
