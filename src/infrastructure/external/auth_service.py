from authlib.integrations.starlette_client import OAuth
from starlette.config import Config
from starlette.middleware.sessions import SessionMiddleware
from nicegui import app
from ..infrastructure.persistence.database import async_session
from sqlmodel import select
from ..domain.models import Setting
import os

# We need a secret key for session
SECRET_KEY = os.getenv("APP_SECRET_KEY", "news_sentinel_secret_key_12345")

# Initialize OAuth
oauth = OAuth()


async def register_oauth():
    # Load credentials from DB or Env
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")

    # Try loading from DB if not in env
    if not client_id or not client_secret:
        async with async_session() as session:
            r1 = await session.exec(
                select(Setting).where(Setting.key == "google_client_id")
            )
            s1 = r1.first()
            if s1:
                client_id = s1.value

            r2 = await session.exec(
                select(Setting).where(Setting.key == "google_client_secret")
            )
            s2 = r2.first()
            if s2:
                client_secret = s2.value

    if client_id and client_secret:
        oauth.register(
            name="google",
            client_id=client_id,
            client_secret=client_secret,
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={
                "scope": "openid email profile https://www.googleapis.com/auth/generative-language.retriever.readonly https://www.googleapis.com/auth/cloud-platform"
            },
        )
        return True
    return False


def init_session_middleware():
    app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)
