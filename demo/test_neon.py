"""Offline tests only: use generated dummy settings and a private SQLite file."""
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import URL, text
from sqlalchemy.ext.asyncio import create_async_engine

import neon_check as probe


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(probe, "PROJECT", self.tmp))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.url = URL.create("postgresql", username="test", password=secrets.token_hex(),
                              host="offline-pooler.example.neon.tech", database="test",
                              query={"sslmode": "verify-full"})

    def test_sources(self):
        with self.assertRaises(probe.SetupError):
            probe.local_url()
        path = self.tmp / ".streamlit/secrets.toml"
        path.parent.mkdir()
        import json
        value = self.url.render_as_string(hide_password=False)
        path.write_text("DATABASE_URL = " + json.dumps(value))
        self.assertTrue(probe.local_url() == value)
        os.environ["DATABASE_URL"] = self.url.set(host="offline.example.neon.tech").render_as_string(hide_password=False)
        self.assertTrue(probe.local_url() == os.environ["DATABASE_URL"])

    def test_unsafe_options(self):
        for options in ({"sslmode": "disable"}, {"channel_binding": "require"}):
            with self.assertRaises(probe.SetupError):
                probe.validate_url(self.url.set(query=options))
        with self.assertRaises(probe.SetupError):
            probe.validate_url(self.url.set(host="localhost"), neon_only=True)

    async def test_simulated_reconnect(self):
        engine = create_async_engine(URL.create("sqlite+aiosqlite", database=str(self.tmp / "test.db")))
        try:
            async with engine.begin() as conn:
                await conn.execute(text(Path(__file__).with_name("limits.sql").read_text()))
                await conn.execute(text("INSERT INTO demo_limits VALUES ('existing', 1, 9)"))
            await probe.persistence(engine)
            async with engine.connect() as conn:
                self.assertEqual(await conn.scalar(text("SELECT hits FROM demo_limits WHERE bucket='existing'")), 9)
                self.assertEqual(await conn.scalar(text("SELECT COUNT(*) FROM demo_limits")), 2)
        finally:
            await engine.dispose()


if __name__ == "__main__":
    unittest.main()
