from datetime import datetime
from typing import Any, Optional

from nicegui import ui
from sqlmodel import desc, func, select

from src.application.eval_service import (
    clear_feedback,
    get_feedback_button_context,
    get_online_metrics,
    submit_feedback,
)
from src.application.prompt_service import reconstruct_trace_prompt
from src.domain.evaluation import classify_outcome
from src.domain.models import (
    AnalysisTrace,
    DecisionStatus,
    Monitor,
    MonitorRun,
    NotificationLog,
    PromptVersion,
    RunStatus,
)
from src.domain.rules import ensure_utc
from src.infrastructure.persistence.database import async_session

from .layout import frame

PAGE_SIZE = 20

SKIPPED_STATUSES = (
    DecisionStatus.SKIPPED_OLDER,
    DecisionStatus.SKIPPED_DUPLICATE,
    DecisionStatus.SKIPPED_CAP,
)


def format_local_dt(dt: Optional[datetime]) -> str:
    """Convert UTC timestamp to server local timezone string for display."""
    if dt is None:
        return "-"
    local_dt = ensure_utc(dt).astimezone()
    return local_dt.strftime("%Y-%m-%d %H:%M:%S %Z")


async def logs_eval_page(
    initial_monitor_id: Optional[int] = None,
    initial_run_id: Optional[int] = None,
) -> None:
    state: dict[str, Any] = {
        "monitor_id": initial_monitor_id,
        "run_id": initial_run_id,
        "decision_filter": "all" if initial_run_id is not None else "analyzed",
        "feedback_filter": "all",
        "prompt_version_id": None,
        "page": 0,
        "expanded_editor_ids": set(),
    }

    async with async_session() as session:
        monitors = (await session.exec(select(Monitor))).all()
        prompt_versions = (await session.exec(select(PromptVersion))).all()
        total_notif_logs = (
            await session.exec(select(func.count()).select_from(NotificationLog))
        ).one()
        total_traces = (
            await session.exec(select(func.count()).select_from(AnalysisTrace))
        ).one()

    monitor_map: dict[int, str] = {m.id: m.name for m in monitors if m.id is not None}
    prompt_map: dict[int, PromptVersion] = {
        pv.id: pv for pv in prompt_versions if pv.id is not None
    }

    monitor_options: dict[Optional[int], str] = {None: "All Monitors"}
    for m_id, m_name in monitor_map.items():
        monitor_options[m_id] = m_name
    prompt_options: dict[Optional[int], str] = {None: "All Prompts"}
    for pv_id, pv in prompt_map.items():
        prompt_options[pv_id] = pv.name
    decision_options: dict[str, str] = {
        "analyzed": "Analyzed (LLM Judged)",
        "model_notify": "Model: Notify",
        "model_filter": "Model: Filter",
        "slack_sent": "Slack Sent",
        "errors": "Analysis Errors",
        "skipped": "Skipped (Older / Dupe / Cap)",
        "all": "All Fetched Articles",
    }
    feedback_options: dict[str, str] = {
        "all": "All Feedback",
        "unreviewed": "Unreviewed",
        "reviewed": "Reviewed",
        "disagreed": "Disagreed (FP / FN)",
    }

    tabs_ref: dict[str, Any] = {}

    @ui.refreshable
    async def kpi_bar() -> None:
        async with async_session() as session:
            metrics = await get_online_metrics(
                session,
                monitor_id=state["monitor_id"],
                prompt_version_id=state["prompt_version_id"],
            )
            analyzed_count_stmt = (
                select(func.count())
                .select_from(AnalysisTrace)
                .where(
                    AnalysisTrace.decision_status.in_(  # type: ignore[attr-defined]
                        (DecisionStatus.ANALYZED, DecisionStatus.ANALYSIS_ERROR)
                    )
                )
            )
            if state["monitor_id"] is not None:
                analyzed_count_stmt = analyzed_count_stmt.where(
                    AnalysisTrace.monitor_id == state["monitor_id"]
                )
            if state["prompt_version_id"] is not None:
                analyzed_count_stmt = analyzed_count_stmt.where(
                    AnalysisTrace.prompt_version_id == state["prompt_version_id"]
                )
            total_analyzed = (await session.exec(analyzed_count_stmt)).one()

        mae_text = (
            f"{metrics.score_mae:.2f} (n={metrics.score_mae_count})"
            if metrics.score_mae is not None
            else "N/A (n=0)"
        )

        with ui.row().classes("w-full gap-3 flex-wrap mb-4"):
            with ui.card().classes("p-3 min-w-[140px]"):
                ui.label("Reviewed").classes("text-xs text-gray-400")
                ui.label(f"{metrics.total} / {total_analyzed}").classes(
                    "text-lg font-bold"
                )
            with ui.card().classes("p-3 min-w-[140px]"):
                ui.label("Precision").classes("text-xs text-gray-400")
                ui.label(f"{metrics.precision * 100:.1f}%").classes(
                    "text-lg font-bold text-green-400"
                )
                ui.label(f"TP={metrics.tp} / FP={metrics.fp}").classes(
                    "text-xs text-gray-500"
                )
            with ui.card().classes("p-3 min-w-[140px]"):
                ui.label("Recall").classes("text-xs text-gray-400")
                ui.label(f"{metrics.recall * 100:.1f}%").classes(
                    "text-lg font-bold text-blue-400"
                )
                ui.label(f"TP={metrics.tp} / FN={metrics.fn}").classes(
                    "text-xs text-gray-500"
                )
            with ui.card().classes("p-3 min-w-[140px]"):
                ui.label("F1 Score").classes("text-xs text-gray-400")
                ui.label(f"{metrics.f1 * 100:.1f}%").classes("text-lg font-bold")
            with ui.card().classes("p-3 min-w-[170px]"):
                ui.label("Score MAE (scored subset)").classes("text-xs text-gray-400")
                ui.label(mae_text).classes("text-lg font-bold text-amber-300")
            with ui.card().classes("p-3 min-w-[140px]"):
                ui.label("Parse Errors").classes("text-xs text-gray-400")
                ui.label(str(metrics.parse_error_count)).classes(
                    "text-lg font-bold text-red-400"
                )

    @ui.refreshable
    async def trace_list() -> None:
        async with async_session() as session:
            stmt = select(AnalysisTrace)

            if state["monitor_id"] is not None:
                stmt = stmt.where(AnalysisTrace.monitor_id == state["monitor_id"])
            if state["run_id"] is not None:
                stmt = stmt.where(AnalysisTrace.run_id == state["run_id"])
            if state["prompt_version_id"] is not None:
                stmt = stmt.where(
                    AnalysisTrace.prompt_version_id == state["prompt_version_id"]
                )

            decision_filter = state["decision_filter"]
            if decision_filter == "analyzed":
                stmt = stmt.where(
                    AnalysisTrace.decision_status == DecisionStatus.ANALYZED
                )
            elif decision_filter == "model_notify":
                stmt = stmt.where(
                    AnalysisTrace.decision_status == DecisionStatus.ANALYZED,
                    AnalysisTrace.model_notify.is_(True),  # type: ignore[union-attr]
                )
            elif decision_filter == "model_filter":
                stmt = stmt.where(
                    AnalysisTrace.decision_status == DecisionStatus.ANALYZED,
                    AnalysisTrace.model_notify.is_(False),  # type: ignore[union-attr]
                )
            elif decision_filter == "slack_sent":
                stmt = stmt.where(AnalysisTrace.notified.is_(True))  # type: ignore[attr-defined]
            elif decision_filter == "errors":
                stmt = stmt.where(
                    AnalysisTrace.decision_status == DecisionStatus.ANALYSIS_ERROR
                )
            elif decision_filter == "skipped":
                stmt = stmt.where(
                    AnalysisTrace.decision_status.in_(SKIPPED_STATUSES)  # type: ignore[attr-defined]
                )

            feedback_filter = state["feedback_filter"]
            if feedback_filter == "unreviewed":
                stmt = stmt.where(
                    AnalysisTrace.human_expected_notify.is_(None)  # type: ignore[union-attr]
                )
            elif feedback_filter == "reviewed":
                stmt = stmt.where(
                    AnalysisTrace.human_expected_notify.is_not(None)  # type: ignore[union-attr]
                )
            elif feedback_filter == "disagreed":
                stmt = stmt.where(
                    AnalysisTrace.human_expected_notify.is_not(None),  # type: ignore[union-attr]
                    AnalysisTrace.model_notify.is_not(None),  # type: ignore[union-attr]
                    AnalysisTrace.human_expected_notify != AnalysisTrace.model_notify,
                )

            stmt = (
                stmt.order_by(
                    desc(AnalysisTrace.created_at),
                    desc(AnalysisTrace.id),
                )
                .offset(state["page"] * PAGE_SIZE)
                .limit(PAGE_SIZE + 1)
            )
            fetched = list((await session.exec(stmt)).all())

        has_next = len(fetched) > PAGE_SIZE
        traces = fetched[:PAGE_SIZE]

        if state["run_id"] is not None:
            with ui.row().classes("items-center gap-2 mb-2"):
                ui.badge(f"Filtered by Run #{state['run_id']}", color="purple")
                ui.button(
                    "Clear Run Filter",
                    on_click=clear_run_filter,
                ).props("flat dense size=sm")

        if not traces:
            ui.label("No traces match the current filters.").classes(
                "text-gray-400 my-6"
            )
            return

        for trace in traces:
            render_trace_card(trace)

        with ui.row().classes("w-full justify-between items-center mt-4"):
            ui.button(
                "Previous",
                on_click=prev_page,
            ).props(f"outline {'disable' if state['page'] == 0 else ''}")
            ui.label(f"Page {state['page'] + 1}").classes("text-sm text-gray-400")
            ui.button(
                "Next",
                on_click=next_page,
            ).props(f"outline {'disable' if not has_next else ''}")

    def render_trace_card(trace: AnalysisTrace) -> None:
        if trace.id is None:
            return
        trace_id = trace.id
        monitor_name = monitor_map.get(trace.monitor_id, f"Monitor #{trace.monitor_id}")
        ctx = get_feedback_button_context(trace)

        with ui.card().classes("w-full p-4 mb-3 border border-gray-700"):
            # Header badges
            with ui.row().classes(
                "w-full justify-between items-center flex-wrap gap-2"
            ):
                with ui.row().classes("items-center gap-2 flex-wrap"):
                    ui.badge(monitor_name, color="indigo")

                    if trace.decision_status == DecisionStatus.ANALYZED:
                        score_val = trace.score if trace.score is not None else 0
                        score_color = (
                            "green"
                            if score_val >= trace.min_score_snapshot
                            else "orange"
                            if score_val >= 4
                            else "grey"
                        )
                        ui.badge(
                            f"Score: {score_val}/{trace.min_score_snapshot}",
                            color=score_color,
                        )
                        if trace.model_notify:
                            ui.badge("Model: Notify", color="teal")
                        else:
                            ui.badge("Model: Filter", color="blue-grey")

                        if trace.notified:
                            ui.badge("Slack送信済", color="green")
                        elif trace.decision_notify:
                            ui.badge("Slack未送信 (送信失敗/未設定)", color="amber")
                    elif trace.decision_status == DecisionStatus.ANALYSIS_ERROR:
                        ui.badge("Analysis Error", color="red")
                    else:
                        ui.badge(
                            f"Skipped: {trace.decision_status.value.replace('skipped_', '')}",
                            color="grey-7",
                        )

                    if trace.prompt_version_name:
                        ui.badge(trace.prompt_version_name, color="slate").props(
                            "outline"
                        )
                    if trace.latency_ms is not None:
                        ui.label(f"{trace.latency_ms}ms").classes(
                            "text-xs text-gray-400"
                        )

                ui.label(
                    f"Published: {format_local_dt(trace.published_at)} | Checked: {format_local_dt(trace.created_at)}"
                ).classes("text-xs text-gray-400")

            # Article details
            with ui.column().classes("w-full gap-1 mt-2"):
                if trace.article_url:
                    ui.link(
                        trace.article_title or "(No title)",
                        trace.article_url,
                        new_tab=True,
                    ).classes("text-base font-bold text-blue-300")
                else:
                    ui.label(trace.article_title or "(No title)").classes(
                        "text-base font-bold"
                    )
                if trace.article_source:
                    ui.label(f"Source: {trace.article_source}").classes(
                        "text-xs text-gray-400"
                    )
                if trace.article_summary:
                    snippet = (
                        trace.article_summary[:280] + "..."
                        if len(trace.article_summary) > 280
                        else trace.article_summary
                    )
                    ui.label(snippet).classes("text-xs text-gray-400")

            # LLM judgment
            if trace.reasoning:
                ui.label(f"Reasoning: {trace.reasoning}").classes(
                    "text-sm text-gray-200 mt-2"
                )
            if trace.error_message:
                ui.label(f"Error: {trace.error_message}").classes(
                    "text-xs text-red-400 mt-1"
                )

            # Online feedback controls (never rendered for skipped_* traces)
            if ctx is not None:
                ui.separator().classes("my-2")
                with ui.row().classes(
                    "w-full items-center justify-between flex-wrap gap-2"
                ):
                    with ui.row().classes("items-center gap-2 flex-wrap"):
                        pos_selected = (
                            trace.human_expected_notify == ctx.positive_expected_notify
                        )
                        neg_selected = (
                            trace.human_expected_notify == ctx.negative_expected_notify
                        )

                        pos_expected = ctx.positive_expected_notify
                        neg_expected = ctx.negative_expected_notify

                        def on_pos_click(
                            tid: int = trace_id,
                            exp: bool = pos_expected,
                            t: AnalysisTrace = trace,
                        ) -> Any:
                            return handle_quick_feedback(tid, exp, t, open_editor=False)

                        def on_neg_click(
                            tid: int = trace_id,
                            exp: bool = neg_expected,
                            t: AnalysisTrace = trace,
                        ) -> Any:
                            return handle_quick_feedback(tid, exp, t, open_editor=True)

                        ui.button(
                            ctx.positive_label,
                            color="green" if pos_selected else "grey-7",
                            on_click=on_pos_click,
                        ).props("dense size=sm")

                        ui.button(
                            ctx.negative_label,
                            color="red" if neg_selected else "grey-7",
                            on_click=on_neg_click,
                        ).props("dense size=sm")

                        ui.button(
                            "スコア・理由を編集",
                            on_click=lambda tid=trace_id: toggle_editor(tid),
                        ).props("flat dense size=sm")

                        if trace.human_expected_notify is not None:
                            ui.button(
                                "評価クリア",
                                on_click=lambda tid=trace_id: handle_clear_feedback(
                                    tid
                                ),
                            ).props("flat dense size=sm color=grey")

                    if trace.human_expected_notify is not None:
                        outcome_text = (
                            classify_outcome(
                                trace.model_notify, trace.human_expected_notify
                            )
                            if trace.model_notify is not None
                            else (
                                "Expected: Notify"
                                if trace.human_expected_notify
                                else "Expected: Filter"
                            )
                        )
                        badge_color = (
                            "green"
                            if outcome_text in ("TP", "TN")
                            else "red"
                            if outcome_text in ("FP", "FN")
                            else "purple"
                        )
                        with ui.row().classes("items-center gap-2"):
                            ui.badge(f"評価済: {outcome_text}", color=badge_color)
                            if trace.human_expected_score is not None:
                                ui.badge(
                                    f"Expected Score: {trace.human_expected_score}/10",
                                    color="amber",
                                ).props("outline")

                if trace.human_ideal_reasoning:
                    ui.label(f"Ideal Reasoning: {trace.human_ideal_reasoning}").classes(
                        "text-xs text-amber-200 mt-1"
                    )
                if trace.human_feedback_note:
                    ui.label(f"Note: {trace.human_feedback_note}").classes(
                        "text-xs text-gray-400"
                    )

                if trace_id in state["expanded_editor_ids"]:
                    with ui.card().classes("w-full p-3 mt-2 bg-slate-900"):
                        default_exp = (
                            trace.human_expected_notify
                            if trace.human_expected_notify is not None
                            else ctx.negative_expected_notify
                        )
                        expected_select = ui.select(
                            options={
                                True: "通知すべき (Relevant)",
                                False: "通知不要 (Irrelevant)",
                            },
                            value=default_exp,
                            label="期待する判定 (Ground Truth)",
                        ).classes("w-full")
                        score_input = ui.number(
                            label="期待スコア (0-10, 任意)",
                            value=trace.human_expected_score,
                            min=0,
                            max=10,
                            step=1,
                            precision=0,
                        ).classes("w-full")
                        reasoning_input = ui.input(
                            label="理想の判定理由 (1文, SFT/DPO学習用・任意)",
                            value=trace.human_ideal_reasoning or "",
                        ).classes("w-full")
                        note_input = ui.input(
                            label="メモ / 失敗タグ (任意)",
                            value=trace.human_feedback_note or "",
                        ).classes("w-full")
                        with ui.row().classes("justify-end gap-2 mt-2"):
                            ui.button(
                                "閉じる",
                                on_click=lambda tid=trace_id: toggle_editor(tid),
                            ).props("flat dense size=sm")

                            def on_save_detail(
                                tid: int = trace_id,
                                es: Any = expected_select,
                                si: Any = score_input,
                                ri: Any = reasoning_input,
                                ni: Any = note_input,
                            ) -> Any:
                                return handle_detailed_feedback(
                                    tid,
                                    bool(es.value),
                                    int(si.value) if si.value is not None else None,
                                    str(ri.value or ""),
                                    str(ni.value or ""),
                                )

                            ui.button(
                                "詳細フィードバックを保存",
                                color="primary",
                                on_click=on_save_detail,
                            ).props("dense size=sm")

            # Debug expansion (reconstructed prompt, thinking, raw output)
            if trace.decision_status in (
                DecisionStatus.ANALYZED,
                DecisionStatus.ANALYSIS_ERROR,
            ):
                with ui.expansion(
                    "Debug Details (Prompt / Thinking / Raw Output)"
                ).classes("w-full mt-2 text-xs"):
                    ui.label(
                        f"Model: {trace.model_name or '-'} | Prompt Hash: {(trace.rendered_prompt_hash or '-')[:12]}"
                    ).classes("text-xs text-gray-400 mb-2")
                    ui.label(
                        f"Hypothesis Snapshot: {trace.hypothesis_snapshot}"
                    ).classes("text-xs text-gray-300 mb-2")

                    pv = (
                        prompt_map.get(trace.prompt_version_id)
                        if trace.prompt_version_id is not None
                        else None
                    )
                    reconstructed = reconstruct_trace_prompt(pv, trace)
                    if reconstructed is not None:
                        ui.label("Reconstructed System Prompt:").classes(
                            "text-xs font-bold text-gray-300 mt-2"
                        )
                        ui.code(reconstructed.system_prompt or "(empty)").classes(
                            "w-full text-xs"
                        )
                        ui.label("Reconstructed User Prompt:").classes(
                            "text-xs font-bold text-gray-300 mt-2"
                        )
                        ui.code(reconstructed.user_prompt).classes("w-full text-xs")

                    if trace.thinking_content:
                        ui.label("Thinking Trace (reasoning_content):").classes(
                            "text-xs font-bold text-purple-300 mt-2"
                        )
                        ui.code(trace.thinking_content).classes("w-full text-xs")

                    if trace.raw_response:
                        ui.label("Raw LLM Response:").classes(
                            "text-xs font-bold text-blue-300 mt-2"
                        )
                        ui.code(trace.raw_response).classes("w-full text-xs")

    @ui.refreshable
    async def runs_table() -> None:
        async with async_session() as session:
            stmt = (
                select(MonitorRun)
                .order_by(
                    desc(MonitorRun.started_at),
                    desc(MonitorRun.id),
                )
                .limit(50)
            )
            if state["monitor_id"] is not None:
                stmt = stmt.where(MonitorRun.monitor_id == state["monitor_id"])
            runs = (await session.exec(stmt)).all()

        if not runs:
            ui.label("No monitor runs recorded yet.").classes("text-gray-400 my-6")
            return

        for run in runs:
            status_color = (
                "green"
                if run.status == RunStatus.SUCCESS
                else "red"
                if run.status == RunStatus.FAILED
                else "amber"
            )
            m_name = monitor_map.get(run.monitor_id, f"Monitor #{run.monitor_id}")
            with ui.card().classes("w-full p-3 mb-2 border border-gray-700"):
                with ui.row().classes(
                    "w-full justify-between items-center flex-wrap gap-2"
                ):
                    with ui.row().classes("items-center gap-2"):
                        ui.badge(f"Run #{run.id}", color="purple")
                        ui.badge(m_name, color="indigo")
                        ui.badge(run.status.value, color=status_color)
                        ui.label(format_local_dt(run.started_at)).classes(
                            "text-xs text-gray-400"
                        )
                    ui.button(
                        "Inspect Traces",
                        on_click=lambda rid=run.id: inspect_run_traces(rid),
                    ).props("outline dense size=sm")

                ui.label(
                    f"Query: {run.effective_query} | Since: {format_local_dt(run.since_at)}"
                ).classes("text-xs text-gray-400 mt-1")
                ui.label(
                    f"Funnel: Fetched {run.fetched_count} → Fresh {run.fresh_count} → "
                    f"Analyzed {run.analyzed_count} → Slack Sent {run.notified_count} "
                    f"(Skipped: {run.skipped_older_count} older, {run.skipped_duplicate_count} dupe, {run.skipped_cap_count} cap)"
                ).classes("text-sm text-gray-200 mt-1")
                if run.error_message:
                    ui.label(f"Error: {run.error_message}").classes(
                        "text-xs text-red-400 mt-1"
                    )

    async def refresh_all() -> None:
        kpi_bar.refresh()
        trace_list.refresh()
        runs_table.refresh()

    async def handle_quick_feedback(
        trace_id: int,
        expected_notify: bool,
        trace: AnalysisTrace,
        *,
        open_editor: bool,
    ) -> None:
        async with async_session() as session:
            await submit_feedback(
                session,
                trace_id,
                expected_notify=expected_notify,
                expected_score=trace.human_expected_score,
                ideal_reasoning=trace.human_ideal_reasoning,
                feedback_note=trace.human_feedback_note,
            )
        if open_editor:
            state["expanded_editor_ids"].add(trace_id)
        ui.notify("Feedback saved", type="positive")
        await refresh_all()

    async def handle_detailed_feedback(
        trace_id: int,
        expected_notify: bool,
        expected_score: Optional[int],
        ideal_reasoning: str,
        feedback_note: str,
    ) -> None:
        try:
            async with async_session() as session:
                await submit_feedback(
                    session,
                    trace_id,
                    expected_notify=expected_notify,
                    expected_score=expected_score,
                    ideal_reasoning=ideal_reasoning,
                    feedback_note=feedback_note,
                )
        except ValueError as exc:
            ui.notify(str(exc), type="negative")
            return
        state["expanded_editor_ids"].discard(trace_id)
        ui.notify("Detailed feedback saved", type="positive")
        await refresh_all()

    async def handle_clear_feedback(trace_id: int) -> None:
        async with async_session() as session:
            await clear_feedback(session, trace_id)
        state["expanded_editor_ids"].discard(trace_id)
        ui.notify("Feedback cleared")
        await refresh_all()

    def toggle_editor(trace_id: int) -> None:
        if trace_id in state["expanded_editor_ids"]:
            state["expanded_editor_ids"].discard(trace_id)
        else:
            state["expanded_editor_ids"].add(trace_id)
        trace_list.refresh()

    def inspect_run_traces(run_id: Optional[int]) -> None:
        state["run_id"] = run_id
        state["decision_filter"] = "all"
        state["page"] = 0
        if "tabs" in tabs_ref and "traces_tab" in tabs_ref:
            tabs_ref["tabs"].set_value(tabs_ref["traces_tab"])
        trace_list.refresh()

    def clear_run_filter() -> None:
        state["run_id"] = None
        state["page"] = 0
        trace_list.refresh()

    def prev_page() -> None:
        if state["page"] > 0:
            state["page"] -= 1
            trace_list.refresh()

    def next_page() -> None:
        state["page"] += 1
        trace_list.refresh()

    def on_filter_change(key: str, value: Any) -> None:
        state[key] = value
        state["page"] = 0
        kpi_bar.refresh()
        trace_list.refresh()
        if key == "monitor_id":
            runs_table.refresh()

    with frame("Logs & Online Eval"):
        if total_notif_logs > 0 and total_traces == 0:
            ui.label(
                "Note: Legacy NotificationLog entries created prior to trace logging are not shown here. "
                "New runs will populate AnalysisTrace and MonitorRun records."
            ).classes("text-xs text-amber-300 mb-2")

        with ui.row().classes("w-full gap-3 items-end flex-wrap mb-3"):
            ui.select(
                options=monitor_options,
                value=state["monitor_id"],
                label="Monitor",
                on_change=lambda e: on_filter_change("monitor_id", e.value),
            ).classes("min-w-[180px]")

            ui.select(
                options=decision_options,
                value=state["decision_filter"],
                label="Status",
                on_change=lambda e: on_filter_change("decision_filter", e.value),
            ).classes("min-w-[200px]")

            ui.select(
                options=feedback_options,
                value=state["feedback_filter"],
                label="Feedback",
                on_change=lambda e: on_filter_change("feedback_filter", e.value),
            ).classes("min-w-[180px]")

            ui.select(
                options=prompt_options,
                value=state["prompt_version_id"],
                label="Prompt Version",
                on_change=lambda e: on_filter_change("prompt_version_id", e.value),
            ).classes("min-w-[180px]")

            ui.button("Refresh", icon="refresh", on_click=refresh_all).props("outline")

        with ui.tabs().classes("w-full") as tabs:
            traces_tab = ui.tab("Traces & Online Eval")
            runs_tab = ui.tab("Monitor Runs")
        tabs_ref["tabs"] = tabs
        tabs_ref["traces_tab"] = traces_tab

        with ui.tab_panels(tabs, value=traces_tab).classes("w-full"):
            with ui.tab_panel(traces_tab):
                await kpi_bar()
                await trace_list()
            with ui.tab_panel(runs_tab):
                await runs_table()
