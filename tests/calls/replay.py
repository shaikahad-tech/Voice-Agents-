# ruff: noqa
"""Replays the caller scripts in calls.txt through the real Desk, text only. No LLM, speech or network.

  replay.py              print every call, and write transcripts.md
  replay.py --file=calls2.txt    round 2 (its own baseline2.json and transcripts2.md)
  replay.py --last       only each call's last turn, for writing a call one line at a time
  replay.py K1 T3        only these calls
  replay.py --save       also store today's routes as baseline.json
  replay.py --diff       print only turns whose reply differs from baseline.json

calls.txt:  "## ID | business | title", then "C:" caller, "N: order 1234567" or "N: phone 98..." a confirmed number for the C above,
"L:" the reply played for the LLM (used only if the turn really goes to the LLM; checked by Desk.check like a real one).
"""
import asyncio, hashlib, json, re, sys, tempfile
from datetime import datetime
from pathlib import Path
HERE = Path(__file__).parent
from voice_agent import desk as deskmod
from voice_agent.config import ROOT, Settings, load_businesses, load_script
from voice_agent.desk import INDIA, Desk, Do
from voice_agent.guards import asks_recording, offers_secret
from voice_agent.ingest import ingest
from voice_agent.numbers import Capture, Format, Kind, Say, Step, groups, wanted
from voice_agent.overlap import AGAIN, HOLD
from voice_agent.redact import REMOVED, redact
from voice_agent.store import Store

NOW = datetime(2026, 12, 21, 11, 30, tzinfo=INDIA).timestamp()  # a Monday
ORDERS = [("482913", "9845012345", "delayed", "2026-12-24"), ("550127", "9845099999", "placed", "2026-12-28"),
          ("731164", "9820011223", "delivered", None), ("660482", "9811122233", "shipped", "2026-12-22")]

SEEN = set()

def parse():
    calls = []
    for raw in (HERE / FILE).read_text().splitlines():
        if raw.startswith("## "):
            i, b, t = (x.strip() for x in raw[3:].split("|")); calls.append({"id": i, "b": b, "title": t, "turns": []})
        elif raw.startswith("C:"): calls[-1]["turns"].append({"c": raw[2:].strip(), "n": [], "l": None})
        elif raw.startswith("N:"):
            k, n = raw[2:].split(); calls[-1]["turns"][-1]["n"].append((Kind[k.upper()], n))
        elif raw.startswith("L:"): calls[-1]["turns"][-1]["l"] = raw[2:].strip()
    return calls

FILE = next((a.split("=")[1] for a in sys.argv if a.startswith("--file=")), "calls.txt")
TAG = "".join(c for c in FILE if c.isdigit())  # calls2.txt -> baseline2.json, transcripts2.md

async def run(call, stores):
    b, script, store = stores[call["b"]]
    d = Desk(call['id'], store, b.approved, b.facts, script.lines, script.topics, script.statuses, b.hours, b.closed, b.about, clock=lambda: NOW)
    fill = lambda name, f: re.sub(r"\{(\w+)\}", lambda m: str(f.get(m[1], b.name if m[1] == "business_name" else m[0])), script.lines[name])
    out, last = [("", "opening", script.opening, ())], script.opening
    cap, first = None, ""
    def said(c, say):  # what the call says while a number that no N: line confirms is being captured
        if c.step is Step.GAVE_UP: d.gave_up(); return "number_given_up", fill("number_given_up", {})
        if say is None: return "(silence)", "(the call says nothing and waits for the keypad)"
        return say.value, fill(say.value, {"digits": ", ".join(groups(c.kind, c.number)) if say is Say.CHECK else ""})
    for t in call["turns"]:
        if cap and not deskmod.danger(t["c"]):
            say = cap.turn(t["c"])
            if cap.step is not Step.DONE:
                route, last = said(cap, say); cap = None if cap.step is Step.GAVE_UP else cap
                out.append((t["c"], route, last, ())); continue
            t = {**t, "n": [(cap.kind, cap.number)]}; cap = None
        asked = d.wants is not None
        heard = redact(t["c"], asked=asked or bool(t["n"])); passages = ()
        # the same order of checks as call.py _turn
        if not deskmod.danger(heard) and not t["n"]:
            route = None
            if HOLD.match(heard) and not d.guide: route = "hold_on"
            elif AGAIN.match(heard) and not d.guide: route = "repeat"
            elif offers_secret(heard): route = "secret_offered"
            elif REMOVED in heard and not wanted(heard): route = "which_number"
            elif asks_recording(heard): route = "recording_answer"
            elif deskmod.OLD_TICKET.search(heard) and not d.wants: pass  # a ticket's number is no order number
            elif found := wanted(heard):
                cap = Capture(d.wants or found[0][0], Format(*b.order_digits), keypad=True)
                route, last = said(cap, cap.start(found[0][1])); out.append((t["c"], route, last, ())); continue
            if route:
                last = last if route == "repeat" else fill(route, {}).replace("{call_notice}", "It is transcribed. The audio is not recorded.")
                out.append((t["c"], route, last, ())); continue
        act = await (d.numbers(heard, t["n"]) if t["n"] else d.turn(heard))
        if act.do is Do.LLM:
            route, passages, text = "LLM", act.passages, t["l"] or "[NO REPLY WRITTEN]"
            if t["l"] and (instead := d.check(text)): route, text = f"LLM>{instead}", fill(instead, {})
        elif act.do is Do.TEXT: route, text = act.name, (fill(act.before, {}) + ' ' if act.before else '') + act.text
        else: route, text = act.name, fill(act.name, act.fields) + (' ' + fill(act.after, {}) if act.after else '')
        last = text
        out.append((t["c"], route, text, passages))
        if act.hang_up: break
    await asyncio.sleep(0.05)
    after = store.open_requests()
    for kind, rows in after.items():
        for r in rows:
            if (key := repr(r)) not in SEEN:
                SEEN.add(key); out.append(("", f"SAVED {kind}", ", ".join(f"{k}={v!r}" for k, v in r.items() if k not in ("id", "key", "at", "state", "start", "until")), ()))
    return out

async def main():
    flags = {a for a in sys.argv[1:] if a.startswith("--")}; ids = {a for a in sys.argv[1:] if not a.startswith("--")}
    stores, db = {}, Path(tempfile.mkdtemp())
    pass
    for i, b in load_businesses().items():
        s = Store(i, db); s.setup(); ingest(s, ["help.txt"], ROOT / "knowledge" / i)
        if i == "mithila":
            for o in ORDERS: s.put_order(*o)
        stores[i] = b, load_script(b, Settings()), s
    base = json.loads((HERE / f"baseline{TAG}.json").read_text()) if (HERE / f"baseline{TAG}.json").exists() else {}
    stamp = hashlib.sha256(Path(deskmod.__file__).read_bytes()).hexdigest()[:12]
    md, new = [f"# Transcripts\n\ndesk.py sha256 {stamp}. LLM replies are PLAYED by the judge, not measured.\n"], {}
    for call in parse():
        if ids and call["id"] not in ids: continue
        got = await run(call, stores); new[call["id"]] = [[r, a] for _, r, a, _ in got]
        lines = [f"## {call['id']} | {call['b']} | {call['title']}"]
        for n, (c, r, a, p) in enumerate(got):
            if c: lines.append(f"{n}. CALLER: {c}")
            tag = f"{r}, PLAYED" if r == "LLM" else r
            lines.append(f"   AGENT [{tag}]: {a}" + (f"\n      passages: {[x[:90] for x in p]}" if r.startswith("LLM") else ""))
        md.append("\n".join(lines) + "\n")
        if "--last" in flags:
            n, (c, r, a, p) = max((x for x in enumerate(got) if x[1][0] or x[0] == 0), key=lambda x: x[0])
            print(f"{call['id']}.{n} C: {c}\n    [{r}] {a}" + (f"\n    passages: {list(p)}" if r.startswith("LLM") else ""))
            for x in got:
                if x[1].startswith("SAVED"): print("    ", x[1], x[2])
        elif "--diff" in flags:
            old = base.get(call["id"], [])
            for n, (c, r, a, _) in enumerate(got):
                if n >= len(old) or old[n] != [r, a]: print(f"{call['id']}.{n} {c}\n   was {old[n] if n < len(old) else None}\n   now {[r, a]}")
        else: print(md[-1])
    if not ids: (HERE / f"transcripts{TAG}.md").write_text("\n".join(md))
    if "--save" in flags: (HERE / f"baseline{TAG}.json").write_text(json.dumps(new, indent=1))
asyncio.run(main())
