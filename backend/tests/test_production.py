"""Offline safeguards. No application startup, live database or external calls."""
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.schemas import UserCreate
from app.core.config import settings
from app.core.request_limits import BodyLimit
from app.db.session import DatabaseConfig


class ProductionTests(unittest.TestCase):
    def test_startup_guards(self):
        valid = settings.model_copy(update=dict(
            environment="production", debug=False, jwt_algorithm="HS256",
            jwt_secret_key="test-only-" * 5, database_url="postgresql://localhost/test",
            groq_api_key="offline", llm_provider="groq", llm_fallback_provider="none",
            cors_origins=["https://portfolio.example.org"]))
        valid.validate_production()
        for change in (dict(debug=True), dict(jwt_secret_key="short"),
                       dict(database_url="sqlite:///test.db"), dict(cors_origins=["*"]),
                       dict(cors_origins=["http://example.com"]), dict(groq_api_key="")):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                valid.model_copy(update=change).validate_production()

    def test_neon_tls(self):
        with patch.object(settings, "environment", "production"), patch.object(
            settings, "database_url", "postgresql://user@localhost/sqlite_test?sslmode=require"
        ):
            cfg = DatabaseConfig()
            self.assertTrue(cfg.is_postgres and not cfg.is_sqlite)
            self.assertTrue(cfg.engine_settings["connect_args"]["ssl"].check_hostname)
            self.assertNotIn("sslmode", cfg.url)
            with patch.object(settings, "database_url", "postgresql://localhost/test?sslmode=disable"):
                with self.assertRaises(ValueError):
                    DatabaseConfig()

    def test_body_limit(self):
        app = FastAPI()
        app.add_middleware(BodyLimit)

        @app.post("/")
        async def size(request: Request):
            return len(await request.body())

        with TestClient(app) as client:
            self.assertEqual(client.post("/", content=b"x"*32768).json(), 32768)
            self.assertEqual(client.post("/", content=iter([b"x"*32768, b"x"])).status_code, 413)

    def test_signup_role(self):
        data = dict(full_name="Example Person", email="offline@example.org",
                    password="TestOnly!823", confirm_password="TestOnly!823")
        self.assertEqual(UserCreate(**data).role.value, "citizen")
        with self.assertRaises(ValidationError):
            UserCreate(**data, role="admin")
