from sqlalchemy import create_engine, text
import os

DB_URL = "sqlite:///news_sentinel.db"
engine = create_engine(DB_URL)


def migrate():
    print("Migrating database...")
    with engine.begin() as conn:
        try:
            conn.execute(
                text("ALTER TABLE monitor ADD COLUMN min_score INTEGER DEFAULT 7")
            )
            print("Added min_score column.")
        except Exception as e:
            print(f"Migration result: {e}")


if __name__ == "__main__":
    migrate()
