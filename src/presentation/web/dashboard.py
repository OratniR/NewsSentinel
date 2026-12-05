from typing import Any

from nicegui import ui
from sqlmodel import select

from src.application.eval_service import delete_monitor_cascade
from src.application.worker import check_news_job
from src.domain.models import Monitor
from src.infrastructure.persistence.database import async_session

from .layout import frame


async def toggle_monitor(monitor: Monitor) -> None:
    monitor.is_active = not monitor.is_active
    async with async_session() as session:
        session.add(monitor)
        await session.commit()
        await session.refresh(monitor)
    ui.notify(f"Monitor {'activated' if monitor.is_active else 'paused'}")
    # Ideally refresh the UI card


async def delete_monitor_task(monitor_id: int) -> None:
    async with async_session() as session:
        await delete_monitor_cascade(session, monitor_id)
    ui.notify("Monitor deleted", type="positive")


async def dashboard_page() -> None:
    @ui.refreshable
    async def monitor_list() -> None:
        async with async_session() as session:
            result = await session.exec(select(Monitor))
            monitors = result.all()

        if not monitors:
            ui.label("No monitors found. Create one!").classes("text-xl text-gray-500")
            ui.button("Create Monitor", on_click=lambda: ui.navigate.to("/monitor/new"))
            return

        with ui.grid(columns=3).classes("w-full gap-4"):
            for monitor in monitors:
                with ui.card().classes("w-full"):
                    with ui.row().classes("justify-between w-full items-center"):
                        ui.label(monitor.name).classes("text-xl font-bold")
                        # Status Dot
                        color = "green" if monitor.is_active else "gray"
                        ui.icon("circle", color=color)

                    ui.label(f"Query: {monitor.rss_query}").classes(
                        "text-sm text-gray-400"
                    )
                    ui.label(f"Threshold: {monitor.min_score}/10").classes(
                        "text-xs font-bold text-blue-400"
                    )

                    with ui.row().classes("items-center gap-2 mt-2"):
                        status_text = monitor.last_run_status or "Never run"
                        ui.label(status_text).classes("text-xs text-gray-500 w-full")

                    with ui.row().classes("mt-4 justify-end w-full gap-2"):
                        ui.button(
                            "Logs",
                            on_click=lambda m=monitor: ui.navigate.to(
                                f"/logs?monitor_id={m.id}"
                            ),
                        ).props("flat small")

                        ui.button(
                            "Edit",
                            on_click=lambda m=monitor: ui.navigate.to(
                                f"/monitor/{m.id}"
                            ),
                        ).props("flat small")

                        # Toggle Button
                        icon = "pause" if monitor.is_active else "play_arrow"
                        label = "Pause" if monitor.is_active else "Resume"
                        ui.button(
                            label,
                            icon=icon,
                            on_click=lambda m=monitor: handle_toggle(m),
                        ).props("flat small")

                        # Delete Button
                        ui.button(
                            icon="delete",
                            color="red",
                            on_click=lambda m=monitor: confirm_delete(m),
                        ).props("flat small")

    async def handle_toggle(monitor: Monitor) -> None:
        await toggle_monitor(monitor)
        monitor_list.refresh()

    def confirm_delete(monitor: Monitor) -> None:
        with ui.dialog() as dialog, ui.card():
            ui.label(f"Delete monitor '{monitor.name}'?")
            with ui.row().classes("w-full justify-end"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button(
                    "Delete",
                    color="red",
                    on_click=lambda: do_delete(monitor.id, dialog),
                )
        dialog.open()

    async def do_delete(monitor_id: int | None, dialog: Any) -> None:
        if monitor_id is None:
            return
        dialog.close()
        await delete_monitor_task(monitor_id)
        monitor_list.refresh()

    async def run_now() -> None:
        ui.notify("Starting manual run...")
        await check_news_job()
        ui.notify("Run completed", type="positive")
        monitor_list.refresh()

    with frame("Dashboard"):
        with ui.row().classes("w-full justify-end mb-4"):
            ui.button("Run Analysis Now", icon="play_circle", on_click=run_now).props(
                "outline"
            )
        await monitor_list()
