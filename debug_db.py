import asyncio

from sqlmodel import desc, select

from src.domain.models import AnalysisTrace, Monitor, MonitorRun
from src.infrastructure.logging_config import bootstrap_cli
from src.infrastructure.persistence.database import async_session, init_db


async def inspect_database(limit: int = 10) -> None:
    await init_db()
    async with async_session() as session:
        monitors = (await session.exec(select(Monitor))).all()
        print(f"=== Monitors ({len(monitors)}) ===")
        for monitor in monitors:
            print(
                f"  id={monitor.id} name={monitor.name!r} active={monitor.is_active} "
                f"min_score={monitor.min_score} last_run_at={monitor.last_run_at}"
            )

        runs = (
            await session.exec(
                select(MonitorRun)
                .order_by(desc(MonitorRun.started_at), desc(MonitorRun.id))  # type: ignore[arg-type]
                .limit(limit)
            )
        ).all()
        print(f"\n=== Recent MonitorRuns (latest {len(runs)}) ===")
        for run in runs:
            print(
                f"  run={run.id} monitor={run.monitor_id} status={run.status.value} "
                f"fetched={run.fetched_count} fresh={run.fresh_count} "
                f"analyzed={run.analyzed_count} slack_sent={run.notified_count} "
                f"skipped(older={run.skipped_older_count}, dupe={run.skipped_duplicate_count}, cap={run.skipped_cap_count}) "
                f"query={run.effective_query!r}"
            )

        traces = (
            await session.exec(
                select(AnalysisTrace)
                .order_by(desc(AnalysisTrace.created_at), desc(AnalysisTrace.id))  # type: ignore[arg-type]
                .limit(limit)
            )
        ).all()
        print(f"\n=== Recent AnalysisTraces (latest {len(traces)}) ===")
        for trace in traces:
            print(
                f"  trace={trace.id} run={trace.run_id} monitor={trace.monitor_id} "
                f"status={trace.decision_status.value} score={trace.score}/{trace.min_score_snapshot} "
                f"model_notify={trace.model_notify} slack_sent={trace.notified} "
                f"human={trace.human_expected_notify} title={trace.article_title!r}"
            )


if __name__ == "__main__":
    bootstrap_cli()
    asyncio.run(inspect_database())
