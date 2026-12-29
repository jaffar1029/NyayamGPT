"""Prepare the Docker context offline from the approved snapshot and local HF cache."""
import hashlib
import json
import shutil
from pathlib import Path

from huggingface_hub import snapshot_download

ROOT = Path(__file__).resolve().parents[1]
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


def package():
    model = Path(snapshot_download("sentence-transformers/all-MiniLM-L6-v2",
                                   revision=REVISION, local_files_only=True))
    dest = ROOT / ".runtime"
    expected = json.loads((ROOT / "scripts/runtime_hashes.json").read_text())
    if dest.exists():
        raise FileExistsError("Move the previous .runtime build directory aside before repackaging")
    for name, digest in expected.items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError(name)
        src = model / relative.relative_to("model") if relative.parts[0] == "model" else ROOT / relative
        target = dest / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        with target.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                raise ValueError(f"Snapshot mismatch: {name}. Recheck against an approved export.")
    print("Verified offline assets:", len(expected))


if __name__ == "__main__":
    package()
