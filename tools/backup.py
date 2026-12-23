"""Encrypted backups: `python -m tools.backup key FILE | make FOLDER --key FILE | restore BACKUP FOLDER --key FILE`.

A backup holds every business's database, the turn records and the business files. Without the key it cannot be read, and a lost key
cannot be replaced: keep a copy of it somewhere other than this computer and other than the backup folder.
shortcut: a whole copy each time, held in memory. Fine up to about 1 GB; then back up in parts.
"""

import argparse
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

from voice_agent.config import ROOT, Settings

KEEP = 14


def new_key(path: Path):
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:  # never replaces a key: old backups would be lost
        f.write(Fernet.generate_key())


def make(folder: Path, key: bytes, data: Path = ROOT / "data", records: Path | None = None, businesses: Path = ROOT / "businesses") -> Path:
    if not list((data / "business").glob("*.db")):
        raise SystemExit(f"no databases in {data / 'business'}: nothing was backed up, and older backups were kept")
    out = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(fileobj=out, mode="w:gz") as tar:
        for db in sorted((data / "business").glob("*.db")):
            copy = Path(tmp) / db.name
            source, target = sqlite3.connect(f"file:{db}?mode=ro", uri=True), sqlite3.connect(copy)
            with target:
                source.backup(target)  # a consistent copy, even while calls are being served
            source.close()
            target.close()
            tar.add(copy, f"business/{db.name}")
        if (turns := records or data / "turns.jsonl").exists():
            tar.add(turns, "turns.jsonl")
        for f in sorted(businesses.glob("*.toml")):
            tar.add(f, f"businesses/{f.name}")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"voice-{time.strftime('%Y%m%d-%H%M%S')}.backup"
    part = path.with_suffix(".part")
    with open(part, "wb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(Fernet(key).encrypt(out.getvalue()))
        f.flush()
        os.fsync(f.fileno())
    check(part, key)
    os.replace(part, path)
    for old in sorted(folder.glob("voice-*.backup"))[:-KEEP]:
        old.unlink()
    return path


def _open(path: Path, key: bytes) -> tarfile.TarFile:
    try:
        return tarfile.open(fileobj=io.BytesIO(Fernet(key).decrypt(path.read_bytes())), mode="r:gz")
    except (InvalidToken, ValueError):
        raise SystemExit("the key is wrong, or the backup is damaged") from None


def restore(path: Path, folder: Path, key: bytes) -> dict[str, int]:
    """Into an empty folder only, so it can never replace live data. Returns the rows found in each table."""
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with _open(path, key) as tar:
        tar.extractall(folder, filter="data")
    for p in [folder, *folder.rglob("*")]:
        p.chmod(0o700 if p.is_dir() else 0o600)
    return count(folder)


def count(folder: Path) -> dict[str, int]:
    found = {}
    for db in sorted((folder / "business").glob("*.db")):
        c = sqlite3.connect(db)
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit(f"{db.name} is damaged")
        for table in ("passages", "orders", "tickets", "callbacks"):
            found[f"{db.stem} {table}"] = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        c.close()
    if (folder / "turns.jsonl").exists():
        found["turns"] = sum(1 for line in open(folder / "turns.jsonl", encoding="utf-8") if json.loads(line))
    return found


def check(path: Path, key: bytes) -> dict[str, int]:
    """Every backup is restored once, into a temporary folder, before it counts as made."""
    with tempfile.TemporaryDirectory() as tmp:
        return restore(path, Path(tmp) / "test", key)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("key").add_argument("file", type=Path)
    for name, args in (("make", ["folder"]), ("restore", ["backup", "folder"])):
        q = sub.add_parser(name)
        for a in args:
            q.add_argument(a, type=Path)
        q.add_argument("--key", type=Path, required=True)
    a = p.parse_args()
    if a.what == "key":
        new_key(a.file)
        print(f"wrote {a.file}. Keep a copy away from this computer: without it no backup can be opened")
        return
    key = a.key.read_bytes().strip()
    if a.what == "make":
        if a.key.resolve().is_relative_to(a.folder.resolve()):
            sys.exit("keep the key out of the backup folder")
        load_dotenv(ROOT / ".env")
        s = Settings.from_env({**os.environ, "VOICE_LLM": "fake"})  # the server's own folders, if they were moved
        path = make(a.folder, key, s.data.parent if s.data.name == "business" else sys.exit("VOICE_DATA must end in /business"), s.records)
        print(f"wrote {path}, and restored it once as a test")
    else:
        print("\n".join(f"{n:6} {k}" for k, n in restore(a.backup, a.folder, key).items()))


if __name__ == "__main__":
    main()
