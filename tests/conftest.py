import io
import os
import wave

# Set before importing the app. Environment variables override .env, so tests
# can never use real credentials.
os.environ.update(
    GEMINI_API_KEY="",
    GEMINI_MODEL="test-model",
    DATABASE_URL="sqlite+aiosqlite:///:memory:",
    REDIS_URL="redis://test.invalid:6379/0",
    JWT_SECRET="test-secret-that-is-long-enough-for-hs256",
    SMTP_HOST="",
    SMTP_USER="",
    SMTP_PASSWORD="",
    SMTP_FROM="",
    SLACK_WEBHOOK_URL="",
    MAX_UPLOAD_MB="1",
    RATE_LIMIT_PER_MINUTE="3",
)

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine

from app import auth as auth_module
from app.config import get_settings
from app.db import get_session, make_session_factory
from app.main import app
from app.models import Base
from app.pipeline.nodes import PipelineDeps
from app.routers import meetings
from app.schemas import ExtractedActions, MeetingSummary, Transcript
from app.services.cache import get_redis

# Full-strength bcrypt would take up most of the test run.
auth_module._passwords.update(bcrypt__rounds=4)


class FakeGemini:
    """Returns fixed results. Set `errors["summarize"]` to make that call raise."""

    model = "test-model"

    def __init__(self):
        self.calls = []
        self.errors = {}

    def _record(self, name):
        self.calls.append(name)
        if name in self.errors:
            raise self.errors[name]

    async def transcribe(self, audio_path, ref):
        self._record("transcribe")
        turns = [
            {"speaker": "Asha", "timestamp": "00:00", "text": "I will send the budget by Friday."},
            {"speaker": "Speaker 2", "timestamp": "00:05", "text": "Great, we launch in May."},
        ]
        return Transcript.model_validate({"turns": turns})

    async def summarize(self, transcript, ref):
        self._record("summarize")
        return MeetingSummary(summary="Budget and launch.", key_decisions=["Launch in May"])

    async def extract_actions(self, transcript, meeting_date, ref):
        self._record("extract_actions")
        return ExtractedActions.model_validate(
            {
                "action_items": [
                    {
                        "task": "Send the budget",
                        "owner": "Asha",
                        "deadline": "2026-05-01",
                        "priority": "high",
                    },
                    {
                        "task": "Book a room",
                        "owner": None,
                        "deadline": None,
                        "priority": "low",
                    },
                ]
            }
        )


class FakeNotifier:
    def __init__(self):
        self.sent = []
        self.error = None

    async def send(self, report, emails):
        self.sent.append((report, emails))
        if self.error:
            raise self.error


def make_wav(seconds=1, rate=8000, fill=b"\0"):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(1)
        f.setframerate(rate)
        f.writeframes(fill * (seconds * rate))
    return buffer.getvalue()


@pytest.fixture
async def sessions(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield make_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def redis():
    client = FakeAsyncRedis(decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
def gemini():
    return FakeGemini()


@pytest.fixture
def notifier():
    return FakeNotifier()


@pytest.fixture
def deps(sessions, redis, gemini, notifier):
    return PipelineDeps(sessions, redis, gemini, notifier)


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    path = tmp_path / "uploads"
    monkeypatch.setattr(get_settings(), "upload_dir", path)
    return path


@pytest.fixture
def queue(monkeypatch):
    """Meeting ids that would have been sent to Celery."""
    queued = []
    monkeypatch.setattr(meetings, "enqueue_meeting", queued.append)
    return queued


@pytest.fixture
async def client(sessions, redis, queue, upload_dir):
    async def session_override():
        async with sessions() as session:
            yield session

    app.dependency_overrides = {get_session: session_override, get_redis: lambda: redis}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides = {}


@pytest.fixture
def login(client):
    async def _login(email="asha@example.com"):
        credentials = {"email": email, "password": "correct horse"}
        await client.post("/auth/register", json=credentials)
        response = await client.post("/auth/login", json=credentials)
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _login


@pytest.fixture
async def auth(login):
    return await login()


@pytest.fixture
def upload(client, auth):
    async def _upload(content=None, filename="standup.wav", headers=auth, **data):
        return await client.post(
            "/meetings",
            files={"file": (filename, make_wav() if content is None else content)},
            data={"title": "Standup", **data},
            headers=headers,
        )

    return _upload
