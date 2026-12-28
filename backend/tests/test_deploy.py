"""Production-config behaviour: hosted Postgres URLs, login throttling."""
from src.api import auth as auth_api
from src.config.settings import Settings


def url(v: str) -> str:
    return Settings(zerx_secret_key="k" * 40, zerx_database_url=v).zerx_database_url


def test_neon_and_render_urls_are_adapted_for_asyncpg():
    neon = "postgresql://u:p@ep-x-123.ap-southeast-1.aws.neon.tech/zerx?sslmode=require&channel_binding=require"
    assert url(neon) == "postgresql+asyncpg://u:p@ep-x-123.ap-southeast-1.aws.neon.tech/zerx?ssl=require"
    assert url("postgres://u:p@h:5432/db") == "postgresql+asyncpg://u:p@h:5432/db"
    assert url("postgresql+asyncpg://u:p@h/db?ssl=require") == "postgresql+asyncpg://u:p@h/db?ssl=require"
    assert url("sqlite+aiosqlite:///./zerx.db") == "sqlite+aiosqlite:///./zerx.db"


async def test_login_throttles_repeated_failures(client, alice):
    email = "throttle@example.com"
    await client.post("/api/auth/register", json={"email": email, "password": "Corr3ct-horse-battery"})
    try:
        for _ in range(auth_api.LOGIN_MAX_FAILURES):
            r = await client.post("/api/auth/login", json={"email": email, "password": "wrong-password-1"})
            assert r.status_code == 401
        # Even the right password is refused while throttled, so guessing can't continue.
        r = await client.post("/api/auth/login", json={"email": email, "password": "Corr3ct-horse-battery"})
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    finally:
        auth_api._login_failures.clear()
    r = await client.post("/api/auth/login", json={"email": email, "password": "Corr3ct-horse-battery"})
    assert r.status_code == 200


async def test_logout_revokes_refresh_token_server_side(client):
    r = await client.post("/api/auth/register", json={"email": "logout@example.com", "password": "password123"})
    cookie = r.cookies.get("zerx_refresh")
    assert cookie and "Path=/api/auth;" in r.headers["set-cookie"]
    access = r.json()["access_token"]
    # The browser sends the cookie to /logout only because its path covers /api/auth.
    r = await client.post("/api/auth/logout", headers={"Authorization": f"Bearer {access}"},
                          cookies={"zerx_refresh": cookie})
    assert r.status_code == 200
    client.cookies.clear()
    stolen = await client.post("/api/auth/refresh", cookies={"zerx_refresh": cookie})
    assert stolen.status_code == 401
