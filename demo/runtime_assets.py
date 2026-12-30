"""Offline release builder and startup checks. No network or model imports."""
import argparse
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path, PureWindowsPath
import shutil
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED
from zlib import error as CompressionError

PROJECT = Path(__file__).resolve().parents[1]
BACKEND = PROJECT / "backend"
MANIFEST = "backend/scripts/runtime_hashes.json"
BUNDLES = {"model": "minilm.zip", "data": "legal.zip"}


class SetupError(Exception):
    """Only use safe, operator-actionable messages, never exception details."""


def exact(relative):
    """Detect Linux-incompatible casing even on case-insensitive filesystems."""
    path = PROJECT
    for part in relative.split("/"):
        if not path.is_dir() or not any(p.name == part for p in path.iterdir()):
            raise SetupError(f"Missing or miscapitalized {relative}. Restore it with this exact spelling.")
        path = path / part
    if not path.is_file():
        raise SetupError(f"Expected a file at {relative}. Restore the release files.")
    return path


def manifest():
    try:
        entries = json.loads(exact(MANIFEST).read_text(encoding="utf-8"))
        if not isinstance(entries, dict) or len(entries) != 17:
            raise ValueError
        for name, digest in entries.items():
            if (name.split("/")[0] not in BUNDLES or "\\" in name or ":" in name
                    or ".." in PureWindowsPath(name).parts or not isinstance(digest, str)
                    or len(digest) != 64):
                raise ValueError
        return entries
    except (ValueError, OSError) as exc:
        raise SetupError(f"Restore the approved 17-file {MANIFEST} from the same release.") from exc


def provision(destination, source="auto"):
    """Read only allowlisted members, verifying bytes before any backend import."""
    try:
        entries = manifest()
        if source == "auto":
            source = "bundles" if (PROJECT / "demo/assets").exists() else "local"
        with ExitStack() as stack:
            archives = {}
            if source == "bundles":
                for group, filename in BUNDLES.items():
                    path = exact("demo/assets/" + filename)
                    archive = stack.enter_context(ZipFile(path))
                    expected = sorted(n for n in entries if n.startswith(group + "/"))
                    if sorted(archive.namelist()) != expected:
                        raise SetupError(f"Wrong contents or filename case in {filename}. Rebuild both archives.")
                    archives[group] = archive
            elif not (BACKEND / ".runtime").is_dir():
                raise SetupError("Missing snapshot. Include demo/assets/minilm.zip and legal.zip "
                                 "or prepare backend/.runtime using backend/scripts/package_runtime.py.")
            for name, digest in entries.items():
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                archive = archives.get(name.split("/")[0])
                with (archive.open(name) if archive else exact("backend/.runtime/" + name).open("rb")) as src:
                    with target.open("wb") as out:
                        shutil.copyfileobj(src, out)
                with target.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                        raise SetupError(f"Checksum mismatch for {name}. Restore the approved release; "
                                         "do not reindex or change the manifest.")
        return sum((destination / name).stat().st_size for name in entries)
    except (BadZipFile, CompressionError, EOFError, NotImplementedError) as exc:
        raise SetupError("Invalid runtime ZIP. Restore both complete archives, not Git LFS pointers.") from exc
    except OSError as exc:
        raise SetupError("Cannot read or copy runtime files. Check permissions and temporary disk space.") from exc


def build():
    folder = PROJECT / "demo/assets"
    folder.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        provision(work, "local")
        entries = manifest()
        for group, filename in BUNDLES.items():
            with ZipFile(work / filename, "w", ZIP_DEFLATED, compresslevel=1) as archive:
                for name in entries:
                    if name.startswith(group + "/"):
                        archive.write(work / name, name)
            if (work / filename).stat().st_size >= 100 * 1024**2:
                raise SetupError(f"{filename} exceeds the GitHub file limit. Split before release.")
        for filename in BUNDLES.values():
            (work / filename).replace(folder / filename)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "check", "local"))
    args = parser.parse_args()
    try:
        if args.action == "build":
            build()
        for relative in ("backend/app/main.py", "backend/app/core/request_limits.py",
                         "backend/app/services/llm_client.py", ".streamlit/config.toml",
                         "demo/requirements.txt", "demo/streamlit_app.py", "demo/bridge.py",
                         "demo/neon_check.py", "demo/display_safety.py", "demo/limits.sql"):
            exact(relative)
        with TemporaryDirectory() as tmp:
            count = provision(Path(tmp), "local" if args.action == "local" else "bundles")
            print(f"Verified 17 runtime files ({count:,} bytes); release paths match exact case.")
    except SetupError as exc:
        parser.exit(1, f"{exc}\n")
