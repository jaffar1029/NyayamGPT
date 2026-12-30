"""Run directly for an opt-in Neon check. Never accept credentials on the CLI."""
import asyncio
import os
from pathlib import Path
import secrets
import sys
import tomllib

from sqlalchemy import text
from sqlalchemy.engine import make_url

from runtime_assets import BACKEND, PROJECT, SetupError


def validate_url(value, *, neon_only=False):
    try:
        url = make_url(value)
    except Exception:
        raise SetupError("Invalid DATABASE_URL. Copy the encoded PostgreSQL URI from Neon.") from None
    if url.drivername not in ("postgres", "postgresql", "postgresql+asyncpg") or not url.host:
        raise SetupError("Set DATABASE_URL to a pooled or direct PostgreSQL endpoint.")
    if neon_only and not url.host.lower().endswith(".neon.tech"):
        raise SetupError("Live check skipped: DATABASE_URL must target a Neon host.")
    if neon_only and not (url.username and url.password and url.database):
        raise SetupError("Include the user, encoded password and database in DATABASE_URL.")
    if url.query.get("channel_binding") == "require":
        raise SetupError("asyncpg cannot enforce channel_binding=require. Use a compatible "
                         "driver if mandatory; otherwise configure verified TLS without that option.")
    if set(url.query) - {"sslmode", "ssl", "channel_binding"} and neon_only:
        raise SetupError("For this check use only sslmode=verify-full in the Neon URI query.")
    for key in ("sslmode", "ssl"):
        if key in url.query and url.query[key] not in ("require", "verify-ca", "verify-full"):
            raise SetupError("Use sslmode=verify-full for the PostgreSQL connection.")


def local_url():
    value = os.environ.get("DATABASE_URL")
    if not value:
        path = PROJECT / ".streamlit/secrets.toml"
        try:
            with path.open("rb") as f:
                value = tomllib.load(f).get("DATABASE_URL")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            raise SetupError("Check permissions and TOML syntax in .streamlit/secrets.toml.") from None
    if not isinstance(value, str) or not value.strip():
        raise SetupError("Not configured: set DATABASE_URL in the environment or root .streamlit/secrets.toml.")
    validate_url(value, neon_only=True)
    return value


async def check():
    os.environ.update(DATABASE_URL=local_url(), ENVIRONMENT="production", DEBUG="false")
    sys.path.insert(0, str(BACKEND))
    from app.db.session import DatabaseManager, db_config
    if not db_config.is_postgres or not db_config.pg_args["ssl"].check_hostname:
        raise SetupError("Refusing to connect without PostgreSQL and verified TLS.")
    engine = await DatabaseManager.get_engine()
    try:
        async with engine.connect() as conn:
            if await conn.scalar(text("SELECT 1")) != 1:
                raise SetupError("Neon connectivity check failed.")
            print("LIVE: PostgreSQL query passed with verified TLS.")
            required = ("alembic_version", "users", "refresh_tokens", "token_blacklist",
                        "chat_sessions", "chat_messages", "demo_limits")
            for table in required:
                if not await conn.scalar(text("SELECT to_regclass(:name) IS NOT NULL"), {"name": table}):
                    raise SetupError("Missing " + table + ". Check the selected database and apply "
                                     "Alembic 0001 and demo/limits.sql using a direct connection.")
        await DatabaseManager.initialize()
        print("LIVE: revision 0001 and required tables found.")
        await persistence(engine)
        print("LIVE: committed probe read back after reconnect.")
    finally:
        await DatabaseManager.shutdown()


async def persistence(engine):
    # One inert, already-expired counter. Never overwrite or delete any row.
    params = {"key": "probe:" + secrets.token_hex(20)}
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO demo_limits (bucket, expires, hits) "
                                "VALUES (:key, 0, 1)"), params)
    await engine.dispose()
    async with engine.connect() as conn:
        hits = await conn.scalar(text("SELECT hits FROM demo_limits WHERE bucket = :key"), params)
        if hits != 1:
            raise SetupError("Persistence check failed: probe not found after reconnect.")


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(check(), timeout=60))
    except SetupError as exc:
        sys.exit(str(exc))
    except Exception:
        # Driver errors and validation exceptions can contain credentials.
        sys.exit("Neon check incomplete. Check network, TLS, credentials, migration and table permissions.")
