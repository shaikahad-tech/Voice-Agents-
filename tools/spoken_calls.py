"""Three real WebRTC calls with real speech models, one per synthetic voice, one at a time. `python -m tools.spoken_calls --work FOLDER`.

Each caller says an OTP, an order number with a pause in it, and a phone number that stops after six digits. The LLM is the local stand-in.
Checked: no OTP digit is stored, spoken or sent, nobody is cut off in a pause, both numbers are right, and every answer starts within 2 s.
"""

import argparse
import asyncio
import json
import random
import re
from pathlib import Path

import httpx
import numpy as np
import uvicorn

from bench.audio import SAY, SR
from bench.texts import DIGITS
from tools.caller import Caller
from tools.numbers_gate import YES, say_all, slowly
from tools.numbers_live import up
from voice_agent.config import ROOT, Settings
from voice_agent.ingest import ingest
from voice_agent.numbers import find
from voice_agent.server import create_app, quiet_logs
from voice_agent.store import Store

OTP, ORDER, PHONE, PAUSE_S = "730518", "618394", "8705512964", 0.95  # set by the Acceptor
TURNS = [("otp", ["My O T P is seven three zero five one eight."]), ("order", ["My order number is six one eight", "three nine four."]),
         ("yes", [YES]), ("phone", ["My phone number is eight seven zero five five one", "two nine six four."]), ("yes", [YES]),
         ("question", ["Can you tell me something about your sofas?"])]


async def main(work: Path, port: int, voices):
    records = work / "turns.jsonl"
    records.unlink(missing_ok=True)
    settings = Settings(port=port, records=records, data=work / "business", keep_rejected_numbers=True)  # to see all that was heard and said
    store = Store("mithila", settings.data)
    store.setup()
    ingest(store, ["help.txt"], ROOT / "knowledge/mithila")
    store.put_order(ORDER, PHONE, "shipped", "2027-01-02")
    sounds = say_all([(v, t) for v in voices for t in [*DIGITS, *(t for _, texts in TURNS for t in texts)]])
    gap = np.zeros(int(PAUSE_S * SR), "float32")
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    server.install_signal_handlers = lambda: None
    running, base, bad, waits = asyncio.create_task(server.serve()), f"http://127.0.0.1:{port}", [], []
    try:
        async with httpx.AsyncClient(base_url=base) as http:
            while not server.started or not (await http.get("/health")).json()["ready"]:
                if running.done():
                    running.result()
                await asyncio.sleep(0.2)
        for voice in voices:
            async with Caller(base, "mithila") as c:
                await c.hear(0)
                await c.quiet(1.2)
                todo = [(name, np.concatenate([sounds[voice, texts[0]], *(x for t in texts[1:] for x in (gap, sounds[voice, t]))]))
                        for name, texts in TURNS]
                again = {"order": ORDER, "phone": PHONE}
                while todo:
                    name, said = todo.pop(0)
                    wait = await c.ask(up(said))
                    waits.append(wait)
                    print(f"{voice.split()[0]:6} {name:11} first sound after {wait and round(float(wait), 2)} s", flush=True)
                    if wait is None or not 0 < wait <= 2:
                        bad.append(f"{voice} {name}: first sound after {wait} s")
                    await c.quiet(1.2)
                    last = [r["agent"] for r in map(json.loads, records.read_text().splitlines()) if r["call_id"] == c.call_id and r["agent"]][-1]
                    if name in again and ("whole number again" in last or "say them all again" in last):  # so they do, once
                        todo.insert(0, (f"{name} again", slowly(sounds, voice, again.pop(name), random.Random(1))))
                call = c.call_id
            await asyncio.sleep(1)
            rows = [r for r in map(json.loads, records.read_text().splitlines()) if r["call_id"] == call]
            for r in rows:
                print("      ", r["kind"], "|", r["caller"], "|", r["agent"], "|", r["errors"] or "")
            got = [(r["capture"]["type"], r["capture"]["result"], r["capture"]["misses"]) for r in rows if r["kind"] == "capture"]
            said = " ".join(r["agent"] for r in rows)
            if [g[:2] for g in got] != [("order", "confirmed"), ("phone", "confirmed")] or "on its way" not in said:
                bad.append(f"{voice}: numbers {got}")
            for r in rows:  # the turn ended although the start of a number had been recognised
                for h in find(r["caller"]) if r["kind"] != "capture" else ():
                    if any(len(h.digits) < len(n) and n.startswith(h.digits) for n in (ORDER, PHONE)):
                        bad.append(f"{voice}: cut off after {r['caller']!r}")
            if "keep that private" not in said:
                bad.append(f"{voice}: the OTP warning was not given")
        async with httpx.AsyncClient() as http:
            sent = (await http.get(f"{app.state.fake.root}/seen")).json()
        asked = json.dumps([m for r in sent for m in r["messages"] if m["role"] != "system"])
        for where, text in (("records", records.read_text()), ("LLM requests", asked)):
            if any(OTP in h.digits or OTP[:4] in h.digits for h in find(re.sub(r"[\"{}\[\]]", " . ", text), loose=True)):
                bad.append(f"OTP digits in the {where}")
        if not sent:
            bad.append("the LLM was never asked, so nothing shows what it is sent")
    finally:
        server.should_exit = True
        await running
    known = [w for w in waits if w]
    print(f"SIMULATED (synthetic voices, stand-in LLM). {len(waits)} answers, first sound p50 {np.median(known):.2f} s, longest {max(known):.2f} s")
    print("PASSED" if not bad else "FAILED\n  " + "\n  ".join(bad))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--port", type=int, default=8713)
    p.add_argument("--voice", default="", help="one voice only, about a minute")
    a = p.parse_args()
    quiet_logs()
    asyncio.run(main(a.work, a.port, [v for v in SAY if v.startswith(a.voice)]))
