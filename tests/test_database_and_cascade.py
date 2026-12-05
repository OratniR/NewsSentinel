from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from src.application.eval_service import delete_monitor_cascade
from src.application.prompt_service import ensure_default_prompt_version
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
from src.infrastructure.persistence.database import attach_sqlite_foreign_keys
from src.presentation.web import dashboard


@pytest_asyncio.fixture
async def fk_db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    attach_sqlite_foreign_keys(engine)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    TestSession = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with TestSession() as session:
        yield session

    await engine.dispose()


@pytest.mark.asyncio
async def test_sqlite_foreign_keys_enabled(fk_db_session):
    pragma_result = await fk_db_session.exec(text("PRAGMA foreign_keys"))
    assert pragma_result.one()[0] == 1

    orphan_trace = AnalysisTrace(
        monitor_id=999999,
        article_url="https://example.com/orphan",
        article_title="Orphan",
        hypothesis_snapshot="H",
        min_score_snapshot=7,
        decision_status=DecisionStatus.ANALYZED,
    )
    fk_db_session.add(orphan_trace)
    with pytest.raises(IntegrityError):
        await fk_db_session.commit()
    await fk_db_session.rollback()


@pytest.mark.asyncio
async def test_cascade_delete_monitor_with_global_evalrun(fk_db_session):
    prompt = await ensure_default_prompt_version(fk_db_session)

    monitor_a = Monitor(
        name="Monitor A",
        rss_query="query a",
        hypothesis="hyp a",
        min_score=7,
    )
    monitor_b = Monitor(
        name="Monitor B",
        rss_query="query b",
        hypothesis="hyp b",
        min_score=7,
    )
    fk_db_session.add(monitor_a)
    fk_db_session.add(monitor_b)
    await fk_db_session.commit()
    await fk_db_session.refresh(monitor_a)
    await fk_db_session.refresh(monitor_b)

    run_a = MonitorRun(
        monitor_id=monitor_a.id,
        since_at=utc_now(),
        effective_query="query a when:2h",
        status=RunStatus.SUCCESS,
    )
    fk_db_session.add(run_a)
    await fk_db_session.flush()

    trace_a1 = AnalysisTrace(
        run_id=run_a.id,
        monitor_id=monitor_a.id,
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        article_url="https://example.com/a1",
        article_title="Article A1",
        hypothesis_snapshot="hyp a",
        min_score_snapshot=7,
        decision_status=DecisionStatus.ANALYZED,
        score=8,
        model_notify=True,
        parse_ok=True,
    )
    trace_a2 = AnalysisTrace(
        run_id=run_a.id,
        monitor_id=monitor_a.id,
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        article_url="https://example.com/a2",
        article_title="Article A2",
        hypothesis_snapshot="hyp a",
        min_score_snapshot=7,
        decision_status=DecisionStatus.ANALYZED,
        score=3,
        model_notify=False,
        parse_ok=True,
    )
    trace_b1 = AnalysisTrace(
        monitor_id=monitor_b.id,
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        article_url="https://example.com/b1",
        article_title="Article B1",
        hypothesis_snapshot="hyp b",
        min_score_snapshot=7,
        decision_status=DecisionStatus.ANALYZED,
        score=9,
        model_notify=True,
        parse_ok=True,
    )
    fk_db_session.add_all([trace_a1, trace_a2, trace_b1])
    fk_db_session.add(
        NotificationLog(
            monitor_id=monitor_a.id,
            article_url="https://example.com/a1",
            title="Article A1",
            relevance_score=8,
            reasoning="Good",
        )
    )
    await fk_db_session.flush()

    # Global EvalRun (monitor_id=None) referencing 2 traces from Monitor A + 1 from Monitor B
    global_eval = EvalRun(
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        model_name="test-model",
        monitor_id=None,
        dataset_size=3,
        status=EvalStatus.COMPLETED,
    )
    # Monitor-scoped EvalRun (monitor_id=monitor_a.id)
    scoped_eval = EvalRun(
        prompt_version_id=prompt.id,
        prompt_version_name=prompt.name,
        model_name="test-model",
        monitor_id=monitor_a.id,
        dataset_size=1,
        status=EvalStatus.COMPLETED,
    )
    fk_db_session.add_all([global_eval, scoped_eval])
    await fk_db_session.flush()

    fk_db_session.add_all(
        [
            EvalRunItem(
                eval_run_id=global_eval.id,
                source_trace_id=trace_a1.id,
                source_article_title="Article A1",
                source_article_url="https://example.com/a1",
                source_monitor_name="Monitor A",
                baseline_model_notify=True,
                predicted_score=8,
                predicted_reasoning="Relevant",
                predicted_notify=True,
                expected_notify=True,
                is_correct=True,
            ),
            EvalRunItem(
                eval_run_id=global_eval.id,
                source_trace_id=trace_a2.id,
                source_article_title="Article A2",
                source_article_url="https://example.com/a2",
                source_monitor_name="Monitor A",
                baseline_model_notify=False,
                predicted_score=2,
                predicted_reasoning="Noise",
                predicted_notify=False,
                expected_notify=False,
                is_correct=True,
            ),
            EvalRunItem(
                eval_run_id=global_eval.id,
                source_trace_id=trace_b1.id,
                source_article_title="Article B1",
                source_article_url="https://example.com/b1",
                source_monitor_name="Monitor B",
                baseline_model_notify=True,
                predicted_score=9,
                predicted_reasoning="Strong",
                predicted_notify=True,
                expected_notify=True,
                is_correct=True,
            ),
            EvalRunItem(
                eval_run_id=scoped_eval.id,
                source_trace_id=trace_a1.id,
                source_article_title="Article A1",
                source_article_url="https://example.com/a1",
                source_monitor_name="Monitor A",
                baseline_model_notify=True,
                predicted_score=8,
                predicted_reasoning="Relevant",
                predicted_notify=True,
                expected_notify=True,
                is_correct=True,
            ),
        ]
    )
    await fk_db_session.commit()

    await delete_monitor_cascade(fk_db_session, monitor_a.id)

    # Monitor A and all its direct rows + scoped EvalRun are removed
    assert await fk_db_session.get(Monitor, monitor_a.id) is None
    assert (
        await fk_db_session.exec(
            select(MonitorRun).where(MonitorRun.monitor_id == monitor_a.id)
        )
    ).all() == []
    assert (
        await fk_db_session.exec(
            select(AnalysisTrace).where(AnalysisTrace.monitor_id == monitor_a.id)
        )
    ).all() == []
    assert (
        await fk_db_session.exec(
            select(NotificationLog).where(NotificationLog.monitor_id == monitor_a.id)
        )
    ).all() == []
    assert await fk_db_session.get(EvalRun, scoped_eval.id) is None

    # Global EvalRun survives with all 3 items; deleted monitor items have NULL source_trace_id + preserved snapshots
    assert await fk_db_session.get(EvalRun, global_eval.id) is not None
    global_items = (
        await fk_db_session.exec(
            select(EvalRunItem).where(EvalRunItem.eval_run_id == global_eval.id)
        )
    ).all()
    assert len(global_items) == 3

    detached = [i for i in global_items if i.source_monitor_name == "Monitor A"]
    assert len(detached) == 2
    assert all(i.source_trace_id is None for i in detached)
    assert {i.source_article_title for i in detached} == {"Article A1", "Article A2"}

    kept = [i for i in global_items if i.source_monitor_name == "Monitor B"]
    assert len(kept) == 1
    assert kept[0].source_trace_id == trace_b1.id


@pytest.mark.asyncio
async def test_dashboard_cascade_delete(fk_db_session):
    prompt = await ensure_default_prompt_version(fk_db_session)
    monitor = Monitor(
        name="To Delete",
        rss_query="test",
        hypothesis="hyp",
        min_score=7,
    )
    fk_db_session.add(monitor)
    await fk_db_session.commit()
    await fk_db_session.refresh(monitor)

    run = MonitorRun(
        monitor_id=monitor.id,
        since_at=utc_now(),
        effective_query="test when:2h",
        status=RunStatus.SUCCESS,
    )
    fk_db_session.add(run)
    await fk_db_session.flush()
    fk_db_session.add(
        AnalysisTrace(
            run_id=run.id,
            monitor_id=monitor.id,
            prompt_version_id=prompt.id,
            prompt_version_name=prompt.name,
            article_url="https://example.com/1",
            article_title="T1",
            hypothesis_snapshot="hyp",
            min_score_snapshot=7,
            decision_status=DecisionStatus.ANALYZED,
            score=7,
            model_notify=True,
            parse_ok=True,
        )
    )
    fk_db_session.add(
        NotificationLog(
            monitor_id=monitor.id,
            article_url="https://example.com/1",
            title="T1",
            relevance_score=7,
            reasoning="ok",
        )
    )
    await fk_db_session.commit()

    class MockSessionMaker:
        def __call__(self):
            return self

        async def __aenter__(self):
            return fk_db_session

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with (
        patch.object(dashboard, "async_session", MockSessionMaker()),
        patch.object(dashboard.ui, "notify") as mock_notify,
    ):
        await dashboard.delete_monitor_task(monitor.id)

    mock_notify.assert_called_once_with("Monitor deleted", type="positive")
    assert await fk_db_session.get(Monitor, monitor.id) is None
    assert (await fk_db_session.exec(select(AnalysisTrace))).all() == []
    assert (await fk_db_session.exec(select(MonitorRun))).all() == []
    assert (await fk_db_session.exec(select(NotificationLog))).all() == []

