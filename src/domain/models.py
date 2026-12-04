from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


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
