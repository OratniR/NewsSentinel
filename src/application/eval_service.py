import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import update
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.domain.evaluation import EvalMetrics, EvalSample, compute_eval_metrics
from src.domain.models import (
    AnalysisTrace,
    DecisionStatus,
    EvalRun,
    EvalRunItem,
    EvalStatus,
    Monitor,
    MonitorRun,
    NotificationLog,
    RunStatus,
    utc_now,
)
from src.domain.rules import ensure_utc

logger = logging.getLogger(__name__)

EVALUABLE_DECISION_STATUSES = (
    DecisionStatus.ANALYZED,
    DecisionStatus.ANALYSIS_ERROR,
)


@dataclass(frozen=True)
class FeedbackButtonContext:
    positive_label: str
    positive_expected_notify: bool
    negative_label: str
    negative_expected_notify: bool
    is_error_trace: bool = False


def get_feedback_button_context(trace: AnalysisTrace) -> FeedbackButtonContext | None:
    """Return UI feedback button labels/ground-truth values strictly from model_notify.

    Returns None for skipped_* traces where the LLM never evaluated the article.
    Decoupled from trace.notified (Slack delivery success) so Slack errors never invert labels.
    """
    if trace.decision_status not in EVALUABLE_DECISION_STATUSES:
        return None

    if trace.model_notify is True:
        return FeedbackButtonContext(
            positive_label="👍 有用 (TP)",
            positive_expected_notify=True,
            negative_label="👎 ノイズ (FP)",
            negative_expected_notify=False,
        )
    if trace.model_notify is False:
        return FeedbackButtonContext(
            positive_label="👍 通知不要 (TN)",
            positive_expected_notify=False,
            negative_label="👎 見逃し (FN)",
            negative_expected_notify=True,
        )
    return FeedbackButtonContext(
        positive_label="通知すべきだった",
        positive_expected_notify=True,
        negative_label="通知不要",
        negative_expected_notify=False,
        is_error_trace=True,
    )


async def cleanup_stale_running_jobs(
    session: AsyncSession,
    *,
    stale_after_minutes: int = 30,
    now: Optional[datetime] = None,
) -> tuple[int, int]:
    """Mark orphaned 'running' MonitorRun and EvalRun rows as failed on startup."""
    current_utc = ensure_utc(now or utc_now())
    cutoff = current_utc - timedelta(minutes=stale_after_minutes)

    stale_monitor_runs = 0
    running_monitor_runs = (
        await session.exec(
            select(MonitorRun).where(MonitorRun.status == RunStatus.RUNNING)
        )
    ).all()
    for run in running_monitor_runs:
        if ensure_utc(run.started_at) <= cutoff:
            run.status = RunStatus.FAILED
            run.completed_at = current_utc
            run.error_message = "Interrupted by process restart"
            session.add(run)
            stale_monitor_runs += 1

    stale_eval_runs = 0
    running_eval_runs = (
        await session.exec(select(EvalRun).where(EvalRun.status == EvalStatus.RUNNING))
    ).all()
    for eval_run in running_eval_runs:
        if ensure_utc(eval_run.created_at) <= cutoff:
            eval_run.status = EvalStatus.FAILED
            eval_run.completed_at = current_utc
            eval_run.error_message = "Interrupted by process restart"
            session.add(eval_run)
            stale_eval_runs += 1

    if stale_monitor_runs > 0 or stale_eval_runs > 0:
        await session.commit()
        logger.warning(
            "Cleaned up stale running jobs: monitor_runs=%d, eval_runs=%d",
            stale_monitor_runs,
            stale_eval_runs,
        )

    return stale_monitor_runs, stale_eval_runs


async def submit_feedback(
    session: AsyncSession,
    trace_id: int,
    *,
    expected_notify: bool,
    expected_score: Optional[int] = None,
    ideal_reasoning: Optional[str] = None,
    feedback_note: Optional[str] = None,
) -> AnalysisTrace:
    """Persist online human ground-truth evaluation on an analyzed AnalysisTrace."""
    trace = await session.get(AnalysisTrace, trace_id)
    if trace is None:
        raise ValueError(f"AnalysisTrace {trace_id} not found")
    if trace.decision_status not in EVALUABLE_DECISION_STATUSES:
        raise ValueError(
            f"Cannot submit feedback for skipped trace (status={trace.decision_status.value})"
        )
    if expected_score is not None and (
        isinstance(expected_score, bool) or not (0 <= expected_score <= 10)
    ):
        raise ValueError(
            f"expected_score must be between 0 and 10, got {expected_score}"
        )

    cleaned_reasoning = (
        ideal_reasoning.strip()
        if ideal_reasoning is not None and ideal_reasoning.strip()
        else None
    )
    cleaned_note = (
        feedback_note.strip()
        if feedback_note is not None and feedback_note.strip()
        else None
    )

    trace.human_expected_notify = expected_notify
    trace.human_expected_score = expected_score
    trace.human_ideal_reasoning = cleaned_reasoning
    trace.human_feedback_note = cleaned_note
    trace.feedback_at = utc_now()
    session.add(trace)
    await session.commit()
    await session.refresh(trace)
    return trace


async def clear_feedback(session: AsyncSession, trace_id: int) -> AnalysisTrace:
    """Reset online feedback fields on an AnalysisTrace."""
    trace = await session.get(AnalysisTrace, trace_id)
    if trace is None:
        raise ValueError(f"AnalysisTrace {trace_id} not found")

    trace.human_expected_notify = None
    trace.human_expected_score = None
    trace.human_ideal_reasoning = None
    trace.human_feedback_note = None
    trace.feedback_at = None
    session.add(trace)
    await session.commit()
    await session.refresh(trace)
    return trace


async def get_online_metrics(
    session: AsyncSession,
    *,
    monitor_id: Optional[int] = None,
    prompt_version_id: Optional[int] = None,
) -> EvalMetrics:
    """Aggregate online evaluation metrics using model_notify vs human_expected_notify."""
    statement = select(AnalysisTrace).where(
        AnalysisTrace.decision_status.in_(EVALUABLE_DECISION_STATUSES),  # type: ignore[attr-defined]
        AnalysisTrace.human_expected_notify.is_not(None),  # type: ignore[union-attr]
    )
    if monitor_id is not None:
        statement = statement.where(AnalysisTrace.monitor_id == monitor_id)
    if prompt_version_id is not None:
        statement = statement.where(
            AnalysisTrace.prompt_version_id == prompt_version_id
        )

    traces = (await session.exec(statement)).all()
    samples = [
        EvalSample(
            predicted_notify=trace.model_notify,
            expected_notify=bool(trace.human_expected_notify),
            predicted_score=trace.score,
            expected_score=trace.human_expected_score,
            parse_ok=bool(trace.parse_ok),
            latency_ms=trace.latency_ms,
        )
        for trace in traces
    ]
    return compute_eval_metrics(samples)


async def delete_monitor_cascade(session: AsyncSession, monitor_id: int) -> None:
    """Delete a monitor and all dependent rows in strict FK-safe order.

    Global EvalRuns (monitor_id IS NULL) are preserved by nullifying EvalRunItem.source_trace_id
    while keeping their immutable snapshot columns intact.
    """
    trace_ids = (
        await session.exec(
            select(AnalysisTrace.id).where(AnalysisTrace.monitor_id == monitor_id)
        )
    ).all()
    valid_trace_ids = [tid for tid in trace_ids if tid is not None]

    # 1. Detach global/any EvalRunItem rows referencing traces of this monitor
    if valid_trace_ids:
        await session.exec(
            update(EvalRunItem)
            .where(EvalRunItem.source_trace_id.in_(valid_trace_ids))  # type: ignore[union-attr]
            .values(source_trace_id=None)
        )

    # 2. Delete EvalRunItem rows belonging to monitor-scoped EvalRuns
    scoped_eval_run_ids = (
        await session.exec(select(EvalRun.id).where(EvalRun.monitor_id == monitor_id))
    ).all()
    valid_eval_run_ids = [eid for eid in scoped_eval_run_ids if eid is not None]
    if valid_eval_run_ids:
        await session.exec(
            delete(EvalRunItem).where(
                EvalRunItem.eval_run_id.in_(valid_eval_run_ids)  # type: ignore[attr-defined]
            )
        )

    # 3. Delete monitor-scoped EvalRuns
    await session.exec(delete(EvalRun).where(EvalRun.monitor_id == monitor_id))  # type: ignore[arg-type]

    # 4. Delete AnalysisTraces
    await session.exec(
        delete(AnalysisTrace).where(AnalysisTrace.monitor_id == monitor_id)  # type: ignore[arg-type]
    )

    # 5. Delete MonitorRuns
    await session.exec(delete(MonitorRun).where(MonitorRun.monitor_id == monitor_id))  # type: ignore[arg-type]

    # 6. Delete NotificationLogs
    await session.exec(
        delete(NotificationLog).where(NotificationLog.monitor_id == monitor_id)  # type: ignore[arg-type]
    )

    # 7. Delete Monitor
    await session.exec(delete(Monitor).where(Monitor.id == monitor_id))  # type: ignore[arg-type]

    await session.commit()
