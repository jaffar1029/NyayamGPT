"""One backend event loop per process; no shared cookies, tokens or transcripts."""
import atexit
from contextlib import ExitStack
import hashlib
import hmac
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import time

from anyio.from_thread import start_blocking_portal
import httpx
from sqlalchemy import text

BACKEND = Path(__file__).resolve().parents[1] / "backend"


def prepare(root, secrets):
    # The backend resolves its staging directory relative to app/. Chroma
    # may mutate its files, so give it an isolated, verified working copy.
    manifest = json.loads((BACKEND / "scripts/runtime_hashes.json").read_text())
    if len(manifest) != 17:
        raise RuntimeError("Unexpected snapshot manifest")
    for name, digest in manifest.items():
        dest = root / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(BACKEND / ".runtime" / name, dest)
        with dest.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise RuntimeError("Snapshot integrity check failed")
    shutil.copytree(BACKEND / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__", ".env*"))
    os.environ.update({key: secrets[key] for key in
                       ("DATABASE_URL", "GROQ_API_KEY", "JWT_SECRET_KEY")})
    os.environ.update(
        ENVIRONMENT="production", DEBUG="false", CORS_ORIGINS='["https://demo.invalid"]',
        VECTOR_DB_PATH=str(root / "data/vectorstore"), EMBEDDING_MODEL=str(root / "model"),
        EMBEDDING_DIMENSION="384", VECTOR_STORE_TYPE="chroma", REDIS_URL="",
        LLM_PROVIDER="groq", LLM_FALLBACK_PROVIDER="none",
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", ANONYMIZED_TELEMETRY="False",
        OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
        TOKENIZERS_PARALLELISM="false",
    )
    sys.path.insert(0, str(root))


class DemoError(Exception):
    pass


async def charge(bucket, maximum):
    from app.db.session import get_db_context
    now = int(time.time())
    # Atomic across workers, committed independently even on a failed login.
    async with get_db_context() as db:
        hits = await db.scalar(text("""
            INSERT INTO demo_limits (bucket, expires, hits) VALUES (:key, :end, 1)
            ON CONFLICT (bucket) DO UPDATE SET
              hits = CASE WHEN demo_limits.expires <= :now THEN 1 ELSE demo_limits.hits + 1 END,
              expires = CASE WHEN demo_limits.expires <= :now THEN :end ELSE demo_limits.expires END
            RETURNING hits
        """), {"key": bucket, "now": now, "end": now + 60})
    if hits > maximum:
        raise DemoError(429)


class Backend:
    def __init__(self, secrets):
        with ExitStack() as stack:
            prepare(Path(stack.enter_context(TemporaryDirectory(ignore_cleanup_errors=True))), secrets)
            from app.main import app
            self.app = app
            self.portal = stack.enter_context(start_blocking_portal())
            stack.enter_context(self.portal.wrap_async_context_manager(app.router.lifespan_context(app)))
            self.portal.call(self.check_limits)
            atexit.register(stack.pop_all().close)

    @staticmethod
    async def check_limits():
        from app.db.session import get_db_context
        async with get_db_context() as db:
            await db.execute(text("SELECT bucket, expires, hits FROM demo_limits LIMIT 0"))

    def call(self, path, data=None, token=""):
        return self.portal.call(self.request, path, data, token)

    async def request(self, path, data, token):
        subject = ""
        if path in ("/auth/signup", "/auth/login"):
            subject = data["email"].strip().casefold()
            await charge("all:" + path, 30)
        elif path.startswith("/chat"):
            subject = (await self.request("/auth/me", None, token))["id"]
            sid = (data or {}).get("session_id")
            if path.startswith("/chat/sessions/"):
                sid = path.removeprefix("/chat/sessions/")
            if sid:
                from app.db.session import get_db_context
                from app.db.crud import get_chat_session
                async with get_db_context() as db:
                    session = await get_chat_session(db, sid)
                    if not session or session.user_id != subject:
                        raise DemoError(403)
        else:
            subject = token or (data or {}).get("refresh_token", "")
        key = hmac.digest(os.environ["JWT_SECRET_KEY"].encode(), subject.encode(), "sha256").hex()
        limit = {"/auth/signup": 3, "/auth/login": 5, "/chat": 10, "/auth/refresh": 10}.get(path)
        if limit:
            await charge(path + ":" + key, limit)
        # Give SlowAPI a stable pseudonymous client rather than one shared localhost.
        transport = httpx.ASGITransport(app=self.app, client=(key[:32], 0))
        headers = {"Authorization": "Bearer " + token} if token else {}
        async with httpx.AsyncClient(transport=transport, base_url="https://demo.invalid") as client:
            response = await client.request("POST" if data is not None else "GET", path,
                                            json=data, headers=headers)
        if not response.is_success:
            raise DemoError(response.status_code)
        return response.json()
