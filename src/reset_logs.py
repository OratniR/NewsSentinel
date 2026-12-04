from sqlmodel import Session, create_engine, delete

from src.domain.models import NotificationLog

DB_URL = "sqlite:///news_sentinel.db"
engine = create_engine(DB_URL)


def reset_logs() -> None:
    with Session(engine) as session:
        print("Clearing all notification logs...")
        session.exec(delete(NotificationLog))
        session.commit()
        print("Logs cleared. You can run analysis again.")


if __name__ == "__main__":
    reset_logs()
