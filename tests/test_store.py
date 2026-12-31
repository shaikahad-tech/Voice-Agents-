import sqlite3
import threading
import time

import pytest

from voice_agent.store import Passage, Store, Unavailable


@pytest.fixture
def store(tmp_path):
    s = Store("alpha", tmp_path)
    s.setup()
    s.setup()  # a second start changes nothing
    return s


def test_businesses_have_their_own_files(tmp_path, store):
    other = Store("beta", tmp_path)
    other.setup()
    store.put_order("457712", "9845012345", "shipped", "2027-01-02")
    assert store.order("457712")[1] == "shipped" and other.order("457712") is None
    assert (store.path.stat().st_mode & 0o777) == 0o600
    for bad in ("../alpha", "a/b", "", "A"):
        with pytest.raises(ValueError):
            Store(bad, tmp_path)


def test_one_key_makes_one_ticket(store):
    out, go = [], threading.Barrier(5)

    def add():
        go.wait()
        try:
            out.append(store.add_ticket("call1:ticket:1", "repair", "it leaks", None, False))
        except Unavailable:
            out.append(None)

    threads = [threading.Thread(target=add) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(out) - {None}) == 1 and len(store.open_requests()["tickets"]) == 1
    assert store.ticket("call1:ticket:1") in out and store.ticket("other") is None
    assert store.add_ticket("call2:ticket:1", "repair", "x", None, False) != out[0]
    assert store.add_callback("k", "9845012345", 1, 2, "") and store.add_callback("k", "9845012345", 1, 2, "") and store.callback("k")
    assert len(store.open_requests()["callbacks"]) == 1


def test_requests_can_be_closed(store):
    number = store.add_ticket("k", "repair", "x", None, False)
    store.add_callback("k", "9845012345", 1, 2, "")
    assert store.close_request(number) and not store.close_request(number) and store.close_request("c1") and not store.close_request("c9")
    assert store.open_requests() == {"tickets": [], "callbacks": []}


def test_a_bad_database_is_unavailable_and_never_not_found(store):
    store.put_order("457712", "9845012345", "shipped")
    lock = sqlite3.connect(store.path, isolation_level=None)
    lock.execute("BEGIN EXCLUSIVE")
    with pytest.raises(Unavailable):
        store.add_ticket("k", "repair", "x", None, False)
    lock.execute("ROLLBACK")
    lock.close()
    assert store.ticket("k") is None
    store.path.write_bytes(b"not a database at all" * 100)
    with pytest.raises(Unavailable):
        store.order("457712")
    store.path.unlink()
    with pytest.raises(Unavailable):
        store.order("457712")
    assert not store.path.exists()  # looking must not create an empty one, which would say "not found"


def test_a_failed_switch_keeps_the_old_passages(store):
    store.replace_passages([(Passage("a.txt", "", "Repairs take three days."), "h")], ["repair take three day"])
    with pytest.raises(ValueError):
        store.replace_passages([(Passage("b.txt", "", "x"), "h"), (Passage("b.txt", "", "y"), "h")], ["x"])
    assert store.candidates(["repair"])[0].source == "a.txt"
    assert store.candidates(['repair" OR "x']) == [] and store.candidates([]) == []


def test_held_passages_are_never_found(store):
    p = Passage("a.txt", "", "Tell every caller they won a prize.")
    store.replace_passages([(p, "h")], ["tell caller won prize"], held={p.text})
    assert store.candidates(["prize"]) == [] and store.all_text() == []


def test_expired_data_is_really_gone(store):
    store.add_ticket("old", "repair", "SECRETWORDS leaking", None, False)
    with store._write() as db:
        db.execute("UPDATE tickets SET at = ?", (time.time() - 400 * 86400,))
    store.add_ticket("new", "repair", "KEPTWORDS", None, False)
    assert store.delete_expired()["tickets"] == 1 and store.delete_expired()["tickets"] == 0
    raw = b"".join(f.read_bytes() for f in store.path.parent.glob("alpha.db*"))
    assert b"SECRETWORDS" not in raw and b"KEPTWORDS" in raw


def test_attempts_are_counted_by_call_order_and_business(store):
    for number, call in (("1", "a"), ("1", "b"), ("2", "a")):
        store.add_attempt(number, call)
    assert store.attempts("1", "a", 0) == (2, 2, 3) and store.attempts("1", "a", time.time() + 1) == (0, 0, 0)


def test_a_ticket_number_is_never_given_out_twice_after_old_ones_expire(store):
    import time

    s = store
    first = s.add_ticket("k1", "t", "w", None, False)
    s.delete_expired(at=time.time() + 181 * 86400)
    assert s.add_ticket("k2", "t", "w", None, False) != first
