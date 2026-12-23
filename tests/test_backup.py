import json
import time

import pytest
from cryptography.fernet import Fernet

from tools.backup import KEEP, make, new_key, restore
from voice_agent.record import forget
from voice_agent.store import Store


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    for b in ("alpha", "beta"):
        s = Store(b, d / "business")
        s.setup()
        s.add_ticket("k", "repair", f"PRIVATE {b}", None, False)
    (d / "turns.jsonl").write_text(json.dumps({"at": time.time(), "caller": "PRIVATE words"}) + "\n")
    return d


def test_a_backup_is_unreadable_and_restores_whole(tmp_path, data):
    key = Fernet.generate_key()
    lock = Store("alpha", data / "business")
    with lock._write():  # while a call is writing
        path = make(tmp_path / "out", key, data)
    assert b"PRIVATE" not in path.read_bytes() and path.stat().st_mode & 0o777 == 0o600
    got = restore(path, tmp_path / "new", key)
    assert got["alpha tickets"] == got["beta tickets"] == got["turns"] == 1
    assert Store("beta", tmp_path / "new/business").open_requests()["tickets"][0]["words"] == "PRIVATE beta"
    with pytest.raises(SystemExit, match="not empty"):
        restore(path, tmp_path / "new", key)
    with pytest.raises(SystemExit, match="key is wrong"):
        restore(path, tmp_path / "other", Fernet.generate_key())


def test_old_backups_are_removed_and_a_key_is_never_replaced(tmp_path, data):
    out, key = tmp_path / "out", Fernet.generate_key()
    out.mkdir()
    for i in range(KEEP + 3):
        (out / f"voice-20200101-0000{i:02}.backup").write_bytes(b"")
    (out / "mine.txt").write_text("not ours")
    make(out, key, data)
    assert len(list(out.glob("voice-*"))) == KEEP and (out / "mine.txt").exists()
    new_key(tmp_path / "k")
    with pytest.raises(FileExistsError):
        new_key(tmp_path / "k")


def test_old_turns_are_deleted(tmp_path):
    f = tmp_path / "turns.jsonl"
    f.write_text(json.dumps({"at": time.time() - 40 * 86400, "caller": "OLD"}) + "\nbroken\n"
                 + json.dumps({"at": time.time(), "caller": "NEW"}) + "\n")
    assert forget(f, 30) == 2 and "OLD" not in f.read_text() and "NEW" in f.read_text() and f.stat().st_mode & 0o777 == 0o600


def test_an_empty_backup_never_replaces_a_good_one(tmp_path, data):
    out, key = tmp_path / "out", Fernet.generate_key()
    good = make(out, key, data)
    with pytest.raises(SystemExit, match="nothing was backed up"):
        make(out, key, tmp_path / "missing")
    assert list(out.iterdir()) == [good]
    restore(good, tmp_path / "new", key)
    assert all(p.stat().st_mode & 0o077 == 0 for p in (tmp_path / "new").rglob("*"))
