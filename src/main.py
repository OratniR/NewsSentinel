from nicegui import ui, app
from dotenv import load_dotenv
import os

from .database import init_db
from .worker import start_scheduler
from .ui.dashboard import dashboard_page
from .ui.monitor_editor import monitor_editor_page
from .ui.settings import settings_page

load_dotenv()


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

    ui.run(title="NewsSentinel", port=8080, dark=True, show=False, reload=True)


if __name__ in {"__main__", "__mp_main__"}:
    main()
