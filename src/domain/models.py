from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from sqlalchemy import (
    Column,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy import Enum as SAEnum
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _enum_column(enum_cls: type[Enum], *, index: bool = False) -> Column[str]:
    return Column(
        SAEnum(
            enum_cls,
            values_callable=lambda cls: [member.value for member in cls],
            native_enum=False,
        ),
        nullable=False,
        index=index,
    )


class DecisionStatus(str, Enum):
    ANALYZED = "analyzed"
    ANALYSIS_ERROR = "analysis_error"
    SKIPPED_OLDER = "skipped_older"
    SKIPPED_DUPLICATE = "skipped_duplicate"
    SKIPPED_CAP = "skipped_cap"


class RunStatus(str, Enum):
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class EvalStatus(str, Enum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Monitor(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    rss_query: str
    hypothesis: str
    min_score: int = Field(default=7)
    is_active: bool = Field(default=True)
    last_run_at: Optional[datetime] = None
    last_run_status: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)


class NotificationLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    monitor_id: int = Field(foreign_key="monitor.id")
    article_url: str = Field(index=True)
    title: str
    relevance_score: int
    reasoning: str
    published_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utc_now)


class Setting(SQLModel, table=True):
    key: str = Field(primary_key=True)
    value: str


class PromptVersion(SQLModel, table=True):
    """Immutable prompt template version. Active ID is stored in Setting."""

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(unique=True, index=True)
    system_prompt: str = Field(default="")
    user_prompt_template: str
    temperature: float = Field(default=0.2)
    top_p: float = Field(default=0.95)
    model_name: Optional[str] = Field(default=None)
    notes: str = Field(default="")
    created_at: datetime = Field(default_factory=utc_now)


class MonitorRun(SQLModel, table=True):
    """Execution summary and fetch-to-notify funnel counts for one monitor run."""

    id: Optional[int] = Field(default=None, primary_key=True)
    monitor_id: int = Field(foreign_key="monitor.id", index=True)
    started_at: datetime = Field(default_factory=utc_now, index=True)
    completed_at: Optional[datetime] = Field(default=None)
    since_at: datetime
    effective_query: str
    fetched_count: int = Field(default=0)
    fresh_count: int = Field(default=0)
    analyzed_count: int = Field(default=0)
    notified_count: int = Field(default=0)
    skipped_older_count: int = Field(default=0)
    skipped_duplicate_count: int = Field(default=0)
    skipped_cap_count: int = Field(default=0)
    status: RunStatus = Field(
        default=RunStatus.RUNNING,
        sa_column=_enum_column(RunStatus, index=True),
    )
    error_message: Optional[str] = Field(default=None)


class AnalysisTrace(SQLModel, table=True):
    """Per-article observability, LLM judgment, and online human feedback record."""

    __table_args__ = (
        Index("ix_trace_monitor_created", "monitor_id", "created_at"),
        Index("ix_trace_feedback_created", "human_expected_notify", "created_at"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    run_id: Optional[int] = Field(default=None, foreign_key="monitorrun.id", index=True)
    monitor_id: int = Field(foreign_key="monitor.id", index=True)
    prompt_version_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("promptversion.id", ondelete="RESTRICT"),
            nullable=True,
            index=True,
        ),
    )
    prompt_version_name: Optional[str] = Field(default=None)

    # Fetched article snapshot
    article_url: str = Field(index=True)
    article_title: str
    article_source: str = Field(default="")
    article_summary: str = Field(default="")
    published_at: Optional[datetime] = Field(default=None)

    # Frozen inference context (rendered prompt reconstructed from PromptVersion)
    hypothesis_snapshot: str
    min_score_snapshot: int
    model_name: Optional[str] = Field(default=None)
    rendered_prompt_hash: Optional[str] = Field(default=None)

    # Decision & LLM output
    decision_status: DecisionStatus = Field(
        sa_column=_enum_column(DecisionStatus, index=True),
    )
    score: Optional[int] = Field(default=None)
    reasoning: Optional[str] = Field(default=None)
    model_notify: Optional[bool] = Field(default=None)
    decision_notify: bool = Field(default=False)
    notified: bool = Field(default=False)
    parse_ok: Optional[bool] = Field(default=None)
    error_message: Optional[str] = Field(default=None)
    raw_response: Optional[str] = Field(default=None)
    thinking_content: Optional[str] = Field(default=None)
    latency_ms: Optional[int] = Field(default=None)

    # Online human evaluation (ground truth)
    human_expected_notify: Optional[bool] = Field(default=None, index=True)
    human_expected_score: Optional[int] = Field(default=None)
    human_ideal_reasoning: Optional[str] = Field(default=None)
    human_feedback_note: Optional[str] = Field(default=None)
    feedback_at: Optional[datetime] = Field(default=None)

    created_at: datetime = Field(default_factory=utc_now, index=True)


class EvalRun(SQLModel, table=True):
    """Offline replay benchmark run of a PromptVersion against labeled traces."""

    id: Optional[int] = Field(default=None, primary_key=True)
    prompt_version_id: int = Field(
        sa_column=Column(
            Integer,
            ForeignKey("promptversion.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        )
    )
    prompt_version_name: str
    model_name: str
    monitor_id: Optional[int] = Field(
        default=None, foreign_key="monitor.id", index=True
    )
    dataset_size: int = Field(default=0)
    tp: int = Field(default=0)
    fp: int = Field(default=0)
    tn: int = Field(default=0)
    fn: int = Field(default=0)
    precision: float = Field(default=0.0)
    recall: float = Field(default=0.0)
    f1: float = Field(default=0.0)
    accuracy: float = Field(default=0.0)
    score_mae: Optional[float] = Field(default=None)
    score_mae_count: int = Field(default=0)
    parse_error_count: int = Field(default=0)
    avg_latency_ms: Optional[float] = Field(default=None)
    status: EvalStatus = Field(
        default=EvalStatus.RUNNING,
        sa_column=_enum_column(EvalStatus, index=True),
    )
    error_message: Optional[str] = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now, index=True)
    completed_at: Optional[datetime] = Field(default=None)


class EvalRunItem(SQLModel, table=True):
    """Per-item replay result linked to a source AnalysisTrace (preserved on monitor delete)."""

    __table_args__ = (
        UniqueConstraint(
            "eval_run_id",
            "source_trace_id",
            name="uq_evalrunitem_run_trace",
        ),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    eval_run_id: int = Field(foreign_key="evalrun.id", index=True)
    source_trace_id: Optional[int] = Field(
        default=None,
        sa_column=Column(
            Integer,
            ForeignKey("analysistrace.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )

    # Immutable snapshots so global EvalRuns stay readable if a monitor is deleted
    source_article_title: str = Field(default="")
    source_article_url: str = Field(default="")
    source_monitor_name: str = Field(default="")
    baseline_model_notify: Optional[bool] = Field(default=None)

    predicted_score: Optional[int] = Field(default=None)
    predicted_reasoning: str = Field(default="")
    predicted_notify: bool = Field(default=False)
    expected_notify: bool
    expected_score: Optional[int] = Field(default=None)
    is_correct: bool = Field(default=False)
    parse_ok: bool = Field(default=True)
    error_message: Optional[str] = Field(default=None)
    raw_response: Optional[str] = Field(default=None)
    thinking_content: Optional[str] = Field(default=None)
    latency_ms: int = Field(default=0)
