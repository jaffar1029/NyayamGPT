"""Demo-specific regression checks; no network or production database."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, patch

from bridge import Backend, DemoError
from display_safety import citation_label, plain_title


class SafetyTests(unittest.IsolatedAsyncioTestCase):
    def test_safe_title(self):
        self.assertEqual(plain_title("भारतीय संविधान"), "भारतीय संविधान")
        self.assertNotIn("[", plain_title("![request](https://example.org)"))
        self.assertNotIn("\u202e", plain_title("text\u202e"))

    def test_link_policy(self):
        for url in ("https://indiacode.gov.in/example", "https://www.legislative.gov.in/a.pdf",
                    "https://indiankanoon.org/search/?formInput=test"):
            self.assertTrue(citation_label(url))
        for url in ("http://indiacode.gov.in", "https://indiacode.gov.in.example.org",
                    "https://indiacode.gov.in@untrusted.example", "https://[", "javascript:void(0)",
                    "https://example.org", "https://indiacode.gov.in\\@example.org"):
            self.assertIsNone(citation_label(url))

    async def test_busy_rejects_before_dispatch(self):
        api = Backend.__new__(Backend)
        api._slots = asyncio.Semaphore(0)
        api._dispatch = AsyncMock()
        with self.assertRaises(DemoError) as exc:
            await api.request("/chat", {}, "dummy")
        self.assertEqual(exc.exception.args, (429,))
        api._dispatch.assert_not_called()

    async def test_shared_quota_blocks_before_generation(self):
        api = Backend.__new__(Backend)
        api.request = AsyncMock(return_value={"id": "test-user"})
        with patch.dict(os.environ, {"JWT_SECRET_KEY": "test"}), patch(
            "bridge.charge", side_effect=[None, DemoError(429)]
        ) as quota:
            with self.assertRaises(DemoError) as exc:
                await api._dispatch("/chat", {"message": "test"}, "dummy")
            self.assertEqual(exc.exception.args, (429,))
            quota.assert_awaited_with("all:/chat", 20)


if __name__ == "__main__":
    unittest.main()
