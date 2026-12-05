import os
from typing import Any

import httpx
from authlib.integrations.starlette_client import OAuthError
from dotenv import load_dotenv
from fastapi import Request
from fastapi.responses import RedirectResponse
from nicegui import app, ui

from .application.eval_service import cleanup_stale_running_jobs
from .application.prompt_service import ensure_default_prompt_version
from .application.worker import start_scheduler
from .domain.models import Setting
from .infrastructure.external.auth_service import (
    init_session_middleware,
    oauth,
    register_oauth,
)
from .infrastructure.logging_config import configure_logging
from .infrastructure.persistence.database import async_session, init_db
from .presentation.web.dashboard import dashboard_page
from .presentation.web.logs_eval import logs_eval_page
from .presentation.web.monitor_editor import monitor_editor_page
from .presentation.web.settings import settings_page

load_dotenv()
configure_logging()

# Initialize Session Middleware
init_session_middleware()


@app.get("/login")
async def login(request: Request) -> Any:
    # Ensure OAuth is registered
    if not await register_oauth():
        return "Error: Google Client ID/Secret not configured in Settings."

    redirect_uri = request.url_for("auth")
    return await oauth.google.authorize_redirect(request, redirect_uri)


@app.get("/auth")
async def auth(request: Request) -> Any:
    try:
        token = await oauth.google.authorize_access_token(request)
    except (OAuthError, httpx.HTTPError, ValueError) as error:
        return f"OAuth Error: {error!s}"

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
async def index_page() -> None:
    await dashboard_page()


@ui.page("/monitor/new")
def new_monitor_page() -> None:
    monitor_editor_page(monitor_id=None)


@ui.page("/monitor/{monitor_id}")
def edit_monitor_page(monitor_id: str) -> None:
    monitor_editor_page(monitor_id=monitor_id)


@ui.page("/logs")
async def logs_page(
    monitor_id: int | None = None,
    run_id: int | None = None,
) -> None:
    await logs_eval_page(initial_monitor_id=monitor_id, initial_run_id=run_id)


@ui.page("/settings")
def config_page() -> None:
    settings_page()


def main() -> None:
    async def bootstrap() -> None:
        # 1. Initialize DB first
        await init_db()

        # 2. Seed default prompt & clean up stale running jobs from prior crashes
        async with async_session() as session:
            await ensure_default_prompt_version(session)
            await cleanup_stale_running_jobs(session)

        # 3. Start Scheduler
        start_scheduler()

        # 4. Register OAuth (depends on DB if it checks for existing config)
        await register_oauth()

    app.on_startup(bootstrap)

    port = int(os.getenv("PORT", "8080"))
    reload = os.getenv("NICEGUI_RELOAD", "false").lower() == "true"

    ui.run(
        title="NewsSentinel",
        host="0.0.0.0",
        port=port,
        dark=True,
        show=False,
        reload=reload,
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
