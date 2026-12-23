"""For the business's own staff: `python -m tools.desk queue|done|tidy|demo BUSINESS`.

queue: open tickets and callbacks. done: close one. tidy: delete expired data. demo: add made-up orders for testing.
"""

import argparse
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from voice_agent.config import ROOT, load_businesses
from voice_agent.desk import INDIA
from voice_agent.store import Store, Unavailable

DEMO = {"tarangini": "45771200", "mithila": "457712", "kaveriya": "4577121"}
DEMO_PHONE = "9845012345"  # fictional


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=["queue", "done", "tidy", "demo"])
    p.add_argument("business", choices=sorted(load_businesses()))
    p.add_argument("item", nargs="?", help="for done: a ticket number, or c and a callback ID, such as c3")
    p.add_argument("--data", type=Path, default=ROOT / "data/business")
    a = p.parse_args()
    s = Store(a.business, a.data)
    try:
        s.setup()
        if a.what == "queue":
            when = lambda t: f"{datetime.fromtimestamp(t, INDIA):%a %d %b %H:%M}"  # noqa: E731
            rows = s.open_requests()
            for t in rows["tickets"]:
                print(f"ticket {t['number']}  {when(t['at'])}  {t['topic']}  {'verified' if t['verified'] else 'NOT VERIFIED'}  "
                      f"order {t['order_number'] or '-'}  phone {t['phone'] or 'NONE GIVEN'}  {t['words']!r}")
            for c in rows["callbacks"]:
                late = "  OVERDUE" if c["window_end"] < time.time() else ""
                print(f"callback c{c['id']}  {when(c['window_start'])} "
                      f"to {datetime.fromtimestamp(c['window_end'], INDIA):%H:%M}  {c['phone']}  {c['words']!r}{late}")
            print(f"{len(rows['tickets'])} tickets and {len(rows['callbacks'])} callbacks open")
        elif a.what == "done":
            if not a.item or not s.close_request(a.item):
                sys.exit("no such open ticket or callback")
            print("closed")
        elif a.what == "tidy":
            print("deleted: " + ", ".join(f"{n} {t}" for t, n in s.delete_expired().items()))
        else:
            due = (datetime.now(INDIA) + timedelta(days=3)).date().isoformat()
            s.put_order(DEMO[a.business], DEMO_PHONE, "shipped", due)
            print(f"order {DEMO[a.business]}, phone {DEMO_PHONE}, shipped, due {due}")
    except Unavailable as e:
        sys.exit(f"the database cannot be used: {e}")


if __name__ == "__main__":
    main()
