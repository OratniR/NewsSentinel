from nicegui import ui, app
from dotenv import load_dotenv
import os
from fastapi import Request
from fastapi.responses import RedirectResponse

from .database import init_db, async_session
from .models import Setting
from .worker import start_scheduler
from .ui.dashboard import dashboard_page
from .ui.monitor_editor import monitor_editor_page
from .ui.settings import settings_page
from .services.auth_service import init_session_middleware, register_oauth, oauth

load_dotenv()

# Initialize Session Middleware
init_session_middleware()


@app.get("/login")
async def login(request: Request):
    # Ensure OAuth is registered
    if not await register_oauth():
        return "Error: Google Client ID/Secret not configured in Settings."

    redirect_uri = request.url_for("auth")
    return await oauth.google.authorize_redirect(request, redirect_uri)


@app.get("/auth")
async def auth(request: Request):
    try:
        token = await oauth.google.authorize_access_token(request)
    except Exception as error:
        return f"OAuth Error: {str(error)}"

    access_token = token.get("access_token")
    # refresh_token = token.get('refresh_token')

    if access_token:
        async with async_session() as session:
            # Upsert token
            existing = await session.get(Setting, "google_access_token")
            if existing:
                existing.value = access_token
                session.add(existing)
            else:
                session.add(Setting(key="google_access_token", value=access_token))

            await session.commit()

    return RedirectResponse(url="/settings")


@ui.page("/")
def index_page():
    dashboard_page()


@ui.page("/monitor/new")
def new_monitor_page():
    monitor_editor_page(monitor_id=None)


@ui.page("/monitor/{monitor_id}")
def edit_monitor_page(monitor_id: str):
    monitor_editor_page(monitor_id=monitor_id)


@ui.page("/settings")
def config_page():
    settings_page()


def main():
    # Initialize DB on startup
    app.on_startup(init_db)

    # Start Scheduler on startup
    app.on_startup(start_scheduler)

    # Try registering oauth on startup (if creds exist in env)
    app.on_startup(register_oauth)

    ui.run(title="NewsSentinel", port=8080, dark=True, show=False, reload=True)


if __name__ in {"__main__", "__mp_main__"}:
    main()
