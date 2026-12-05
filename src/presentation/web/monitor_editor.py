import os

from dotenv import load_dotenv
from nicegui import ui
from sqlmodel import select

from src.application.prompt_service import (
    get_active_prompt_version,
    prompt_version_to_config,
)
from src.domain.models import Monitor, Setting
from src.infrastructure.external.google_news_fetcher import GoogleNewsFetcher
from src.infrastructure.external.nvidia_service import (
    DEFAULT_NVIDIA_MODEL,
    NvidiaService,
)
from src.infrastructure.persistence.database import async_session

from .layout import frame


async def get_config(key: str, default: str | None = None) -> str | None:
    async with async_session() as session:
        result = await session.exec(select(Setting).where(Setting.key == key))
        setting = result.first()
        return setting.value if setting else default


def monitor_editor_page(monitor_id: str | None = None) -> None:
    # State
    name_input = ui.input("Monitor Name").classes("w-full")
    query_input = (
        ui.input("Search Query (Google News RSS)")
        .classes("w-full")
        .props('placeholder="e.g. TSMC Arizona"')
    )
    hypothesis_input = (
        ui.textarea("Hypothesis / Context")
        .classes("w-full h-32")
        .props('placeholder="Describe what you are looking for..."')
    )
    min_score_input = ui.slider(min=0, max=10, value=7).props(
        'label-always color="green"'
    )
    ui.label("Notification Threshold (0-10)").classes("text-xs text-gray-400")

    preview_container = ui.column().classes("w-full mt-4 gap-4")

    async def load_monitor() -> None:
        if not monitor_id:
            return
        try:
            m_id = int(monitor_id)
            async with async_session() as session:
                monitor = await session.get(Monitor, m_id)
                if monitor:
                    name_input.value = monitor.name
                    query_input.value = monitor.rss_query
                    hypothesis_input.value = monitor.hypothesis
                    min_score_input.value = monitor.min_score
        except ValueError:
            ui.notify("Invalid Monitor ID", type="negative")

    async def save_monitor() -> None:
        if not name_input.value or not query_input.value or not hypothesis_input.value:
            ui.notify("Please fill all fields", type="warning")
            return

        async with async_session() as session:
            if monitor_id:
                monitor = await session.get(Monitor, int(monitor_id))
                if not monitor:
                    return
                monitor.name = name_input.value
                monitor.rss_query = query_input.value
                monitor.hypothesis = hypothesis_input.value
                monitor.min_score = int(min_score_input.value)
                session.add(monitor)
            else:
                monitor = Monitor(
                    name=name_input.value,
                    rss_query=query_input.value,
                    hypothesis=hypothesis_input.value,
                    min_score=int(min_score_input.value),
                    is_active=True,
                )
                session.add(monitor)
            await session.commit()
            ui.notify("Monitor Saved!", type="positive")
            ui.navigate.to("/")

    async def run_preview() -> None:
        preview_container.clear()
        if not query_input.value:
            ui.notify("Please enter a query first", type="warning")
            return

        with preview_container:
            ui.spinner("dots", size="lg")

        # 1. Fetch
        fetcher = GoogleNewsFetcher()
        articles = await fetcher.fetch(query_input.value)

        preview_container.clear()

        if not articles:
            with preview_container:
                ui.label("No articles found for this query.").classes("text-red-400")
            return

        # 2. Analyze top 3 using active PromptVersion
        load_dotenv()
        api_key = await get_config("nvidia_api_key") or os.getenv("NVIDIA_API_KEY")
        model_name = (
            await get_config("nvidia_model", DEFAULT_NVIDIA_MODEL)
            or DEFAULT_NVIDIA_MODEL
        )
        async with async_session() as session:
            active_prompt = await get_active_prompt_version(session)
        prompt_config = prompt_version_to_config(active_prompt)
        effective_model = prompt_config.model_name or model_name
        preview_min_score = int(min_score_input.value)

        ai = NvidiaService(
            api_key=api_key,
            model_name=effective_model,
        )

        with preview_container:
            ui.label(
                f"Found {len(articles)} articles. Analyzing top 3 with {effective_model} (prompt: {active_prompt.name})..."
            ).classes("text-sm text-gray-500")

            for article in articles[:3]:
                with ui.card().classes("w-full p-4 border border-gray-700"):
                    ui.label(article["title"]).classes("text-lg font-bold")
                    ui.link(article["source"], article["link"]).classes(
                        "text-sm text-blue-400 mb-2"
                    )
                    ui.label(article["summary"]).classes("text-sm text-gray-400 mb-2")

                    # AI Result placeholder
                    result_row = ui.row().classes("items-center gap-2")
                    with result_row:
                        ui.spinner("dots", size="sm")
                        ui.label("Analyzing...")

                    # Run analysis
                    analysis = await ai.analyze_relevance_detailed(
                        hypothesis_input.value,
                        article,
                        prompt_config=prompt_config,
                        min_score=preview_min_score,
                    )

                    # Update UI
                    result_row.clear()
                    with result_row:
                        if analysis.parse_ok:
                            color = (
                                "green"
                                if analysis.score >= preview_min_score
                                else "orange"
                                if analysis.score >= 4
                                else "red"
                            )
                            ui.badge(
                                f"Score: {analysis.score}/10", color=color
                            ).classes("text-lg")
                        else:
                            ui.badge("Parse/API Error", color="red").classes("text-lg")
                        ui.label(analysis.reasoning).classes("italic text-gray-300")
                        ui.label(f"({analysis.latency_ms}ms)").classes(
                            "text-xs text-gray-500"
                        )

                    if analysis.thinking_content or analysis.raw_response:
                        with ui.expansion("Debug (Thinking / Raw)").classes(
                            "w-full mt-2 text-xs"
                        ):
                            if analysis.thinking_content:
                                ui.label("Thinking:").classes(
                                    "font-bold text-purple-300"
                                )
                                ui.code(analysis.thinking_content).classes("w-full")
                            if analysis.raw_response:
                                ui.label("Raw Response:").classes(
                                    "font-bold text-blue-300"
                                )
                                ui.code(analysis.raw_response).classes("w-full")

                    if analysis.thinking_content or analysis.raw_response:
                        with ui.expansion("Debug (Thinking / Raw)").classes(
                            "w-full mt-2 text-xs"
                        ):
                            if analysis.thinking_content:
                                lbl = ui.label("Thinking:")
                                lbl.classes("font-bold text-purple-300")
                                ui.code(analysis.thinking_content).classes("w-full")
                            if analysis.raw_response:
                                lbl = ui.label("Raw Response:")
                                lbl.classes("font-bold text-blue-300")
                                ui.code(analysis.raw_response).classes("w-full")

    with frame("Monitor Editor"):
        with ui.card().classes("w-full max-w-3xl mx-auto p-6"):
            name_input
            query_input
            hypothesis_input
            min_score_input

            with ui.row().classes("mt-4 justify-between w-full"):
                ui.button(
                    "Preview Results", on_click=run_preview, icon="science"
                ).props("outline")
                ui.button("Save Monitor", on_click=save_monitor, icon="save")

            ui.separator().classes("my-6")
            ui.label("Preview Output").classes("text-xl font-bold mb-2")
            preview_container

    # Trigger load
    ui.timer(0.1, load_monitor, once=True)
