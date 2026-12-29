"""
Test setup: a real S3-compatible server (moto) stands in for R2, a temp SQLite
DB stands in for Postgres. Env must be set before any `src` import.
"""
import os
import tempfile

import boto3
import pytest
from moto.server import ThreadedMotoServer

_server = ThreadedMotoServer(port=0, verbose=False)
_server.start()
_host, _port = _server.get_host_and_port()
_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name

os.environ.update({
    "ZERX_ENV": "test",
    "ZERX_SECRET_KEY": "x" * 48,
    "ZERX_USER_CONNECTIONS": "false",  # no live OpenRouter model listing in tests
    "ZERX_OWN_SEARCH": "false", "ZERX_OWL_CRAWL_MINUTES": "0",  # no live crawling or Google News calls in tests
    "ZERX_OPENROUTER_MODELS": "",  # tests route every free OpenRouter model unless a test narrows it
    # Tests must not pick up a developer's backend/.env (real Google client).
    "ZERX_GOOGLE_CLIENT_ID": "", "ZERX_GOOGLE_CLIENT_SECRET": "",
    # Set ZERX_TEST_DATABASE_URL to run against Postgres (must be an empty, throwaway database).
    "ZERX_DATABASE_URL": os.environ.get("ZERX_TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{_db}",
    "ZERX_R2_ACCESS_KEY_ID": "test",
    "ZERX_R2_SECRET_ACCESS_KEY": "test",
    "ZERX_R2_BUCKET_NAME": "zerx-test",
    "ZERX_R2_ENDPOINT": f"http://{_host}:{_port}",
})
boto3.client("s3", endpoint_url=os.environ["ZERX_R2_ENDPOINT"], region_name="us-east-1",
             aws_access_key_id="test", aws_secret_access_key="test").create_bucket(Bucket="zerx-test")

import httpx  # noqa: E402
from main import app  # noqa: E402
from src.models.db import create_tables  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
async def _tables():
    await create_tables()
    yield
    _server.stop()
    os.unlink(_db)


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


_n = 0


async def _new_user(client) -> dict:
    global _n
    _n += 1
    r = await client.post("/api/auth/register", json={"email": f"u{_n}@example.com", "password": "password123"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
async def alice(client):
    return await _new_user(client)


@pytest.fixture
async def bob(client):
    return await _new_user(client)
