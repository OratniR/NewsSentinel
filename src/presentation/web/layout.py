from contextlib import contextmanager
from typing import Iterator

from nicegui import ui


@contextmanager
def frame(page_title: str) -> Iterator[None]:
    """
    Standard layout with Header, Left Drawer (Navigation), and Main Content.
    """
    with ui.header().classes("items-center justify-between bg-primary text-white"):
        ui.label("NewsSentinel").classes("text-xl font-bold")
        ui.label(page_title).classes("text-lg opacity-80")
        # Maybe add a status indicator for the scheduler/worker here later

    with ui.left_drawer(value=True).classes("bg-blue-100 dark:bg-slate-800"):
        with ui.column():
            ui.link("Dashboard", "/").classes("text-lg")
            ui.link("New Monitor", "/monitor/new").classes("text-lg")
            ui.link("Logs & Eval", "/logs").classes("text-lg")
            ui.link("Settings", "/settings").classes("text-lg")

    with ui.column().classes("w-full p-4"):
        yield
