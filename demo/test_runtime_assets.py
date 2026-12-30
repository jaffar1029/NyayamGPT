"""Offline negative cases; never change the real release or read credentials."""
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import runtime_assets as assets
from bridge import credentials


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(assets, "PROJECT", self.root))
        self.enterContext(patch.object(assets, "BACKEND", self.root / "backend"))
        manifest = self.root / assets.MANIFEST
        manifest.parent.mkdir(parents=True)
        self.entries = {f"model/{i}": hashlib.sha256(b"test").hexdigest() for i in range(17)}
        manifest.write_text(json.dumps(self.entries))
        self.folder = self.root / "demo/assets"
        self.folder.mkdir(parents=True)

    def load(self):
        assets.provision(self.root / "output")

    def test_missing_bundle(self):
        with self.assertRaisesRegex(assets.SetupError, "minilm.zip"):
            self.load()

    def test_case_mismatch(self):
        (self.folder / "MiniLM.zip").touch()
        with self.assertRaisesRegex(assets.SetupError, "miscapitalized"):
            self.load()

    def test_truncated_archive(self):
        (self.folder / "minilm.zip").write_bytes(b"PK")
        with self.assertRaisesRegex(assets.SetupError, "Invalid runtime ZIP"):
            self.load()

    def test_wrong_hash(self):
        with ZipFile(self.folder / "minilm.zip", "w") as archive:
            for name in self.entries:
                archive.writestr(name, b"changed")
        with ZipFile(self.folder / "legal.zip", "w"):
            pass
        with self.assertRaisesRegex(assets.SetupError, "Checksum mismatch"):
            self.load()

    def test_credentials(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://localhost/test"}, clear=True):
            with self.assertRaisesRegex(assets.SetupError, "GROQ_API_KEY"):
                credentials({})
            config = credentials({"JWT_SECRET_KEY": "x" * 40, "GROQ_API_KEY": "unused"})
            self.assertEqual(config["DATABASE_URL"], os.environ["DATABASE_URL"])


if __name__ == "__main__":
    unittest.main()
