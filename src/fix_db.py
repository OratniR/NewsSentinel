from sqlmodel import Session, select, create_engine
from src.models import Setting, Monitor

DB_URL = "sqlite:///news_sentinel.db"
engine = create_engine(DB_URL)


def fix_and_inspect():
    with Session(engine) as session:
        # 1. Fix Gemini Model Setting
        statement = select(Setting).where(Setting.key == "gemini_model")
        results = session.exec(statement)
        setting = results.first()

        if setting:
            print(f"Current Model Setting: {setting.value}")
            if "1.5-flash" in setting.value:
                print("Updating to gemini-2.5-flash...")
                setting.value = "gemini-2.5-flash"
                session.add(setting)
                session.commit()
                print("Updated.")
        else:
            print("No model setting found (will use default).")

        # 2. Inspect Monitor Thresholds
        monitors = session.exec(select(Monitor)).all()
        print("\nMonitors:")
        for m in monitors:
            print(f"ID: {m.id} | Name: {m.name} | Threshold (min_score): {m.min_score}")


if __name__ == "__main__":
    fix_and_inspect()
