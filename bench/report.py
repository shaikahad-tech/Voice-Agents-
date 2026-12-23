"""Selection and the written report. Reads only the raw rows."""

import json
from collections import defaultdict

import numpy as np

from bench.engines import COMMERCIAL, STT, TTS
from bench.load import LIMIT
from bench.pins import ROOT, sha256

KINDS = ("order", "phone", "name")


def rows(out, prefix):
    found = []
    for f in sorted(out.glob(f"{prefix}*.jsonl")):
        if f.stem == prefix or f.stem.startswith(prefix + "-"):
            found += [json.loads(line) for line in f.read_text().splitlines()]
    return found


def pct(values, q):
    return float(np.percentile(values, q))


def failed(out):
    return {r["model"]: r for r in rows(out, "failed")}


def latency(out, name):
    """(per-run p50s, per-run p95s, n, source, virtual p50, real p50). Virtual clock unless it is 50 ms off (decision 11)."""
    mine = [r for r in rows(out, "latency") if r["model"] == name]
    real = {r["clip"]: r["latency_s"] for r in mine if r["pace"] == "real"}
    virtual = [r for r in mine if r["pace"] == "virtual"]
    same = [r["latency_s"] for r in virtual if r["clip"] in real]
    v50, r50 = pct(same, 50), pct(list(real.values()), 50)
    use, source = (virtual, "virtual clock") if abs(v50 - r50) <= 0.05 else ([r for r in mine if r["pace"] == "real"], "real time")
    runs = defaultdict(list)
    for r in use:
        runs[r["round"]].append(r["latency_s"])
    return [pct(v, 50) for v in runs.values()], [pct(v, 95) for v in runs.values()], len(use), source, v50, r50


def compute_per_second(out, file, name):
    r = [x for x in rows(out, file) if x["model"] == name and not x.get("cold") and x.get("pace") != "real"]
    return sum(x.get("compute_s", x.get("total_s", 0)) for x in r) / sum(x["audio_s"] for x in r)


def entity_hits(out, name, cond="phone_noise"):
    return {r["clip"]: r["exact"] for r in rows(out, "accuracy") if r["model"] == name and r["condition"] == cond and r["kind"] in KINDS}


def within_noise(out, a, b, n=10000):
    """95% paired bootstrap interval of the exact-match difference over the same clips includes zero."""
    ha, hb = entity_hits(out, a), entity_hits(out, b)
    d = np.array([int(ha[k]) - int(hb[k]) for k in sorted(ha)])
    means = np.random.default_rng(9).choice(d, (n, len(d))).mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return bool(lo <= 0 <= hi), float(d.mean()), float(lo), float(hi)


def real_speaker_gap(out, a, b, n=4000):
    """Word error rate of a minus b on real speakers in phone plus noise, with a 95% paired bootstrap interval (decision 26)."""
    side = {m: {r["clip"]: (r["wrong"], r["words"]) for r in rows(out, "accuracy")
                if r["model"] == m and r["condition"] == "phone_noise" and r["source"] == "common_voice"} for m in (a, b)}
    clips = sorted(side[a])
    x, y = (np.array([side[m][c] for c in clips]) for m in (a, b))
    rate = lambda v: v[..., 0].sum(-1) / v[..., 1].sum(-1)  # noqa: E731
    i = np.random.default_rng(9).integers(0, len(clips), (n, len(clips)))
    lo, hi = np.percentile(rate(x[i]) - rate(y[i]), [2.5, 97.5])
    return float(rate(x) - rate(y)), float(lo), float(hi), float(rate(x))


def eligible_stt(out):
    return [n for n in STT if n in COMMERCIAL and n not in failed(out) and np.median(latency(out, n)[1]) <= LIMIT]


def _tts(out, name):
    return [r for r in rows(out, "tts") if r["model"] == name and not r["cold"]]


def eligible_tts(out):
    ok = []
    for n in TTS:
        r = _tts(out, n) if n in COMMERCIAL and n not in failed(out) else []
        if r and pct([x["first_s"] for x in r], 95) <= LIMIT and not any(x["underruns"] or x["skipped"] for x in r):
            ok.append(n)
    return ok


def choose_stt(out, safe):
    """Best exact match on order numbers, phones and names under phone plus noise; if within noise, most safe streams."""
    names = eligible_stt(out)
    if not names:
        return {"best": None, "chosen": None, "ranked": [], "tied": [], "clearest": None, "good": [], "decision_12_alone": None, "untested": []}
    ranked = sorted(names, key=lambda n: -sum(entity_hits(out, n).values()))
    tied = [n for n in ranked if n == ranked[0] or within_noise(out, ranked[0], n)[0]]
    streams = lambda n: safe[n]["safe"] if n in safe else 0  # noqa: E731
    clearest = min(names, key=lambda n: real_speaker_gap(out, n, names[0])[0])
    good = [n for n in tied if real_speaker_gap(out, n, clearest)[1] <= 0]  # decision 26
    pool = good or [ranked[0]]
    return {"best": ranked[0], "chosen": max(pool, key=streams) if safe else pool[0], "ranked": ranked, "tied": tied, "clearest": clearest, "good": good,
            "decision_12_alone": max(tied, key=streams) if safe and all(n in safe for n in tied) else None, "untested": [n for n in tied if n not in safe]}


def choose_tts(out, safe):
    names = [n for n in eligible_tts(out) if n in safe]
    ranked = sorted(names, key=lambda n: -safe[n]["safe"])
    return {"chosen": ranked[0] if ranked else None, "ranked": ranked}


def table(head, body):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in body)])


def ms(x):
    return "-" if x is None else f"{x * 1000:.0f}"


def spread(v):
    return f"{ms(float(np.median(v)))} ({ms(min(v))}-{ms(max(v))})"


def host_now():
    from voice_agent.limits import host

    return host()


def capacity_json(out, linux):
    chosen = (rows(out, "chosen") or [None])[-1]
    sides = {}
    for host, d in (("macos", out), ("linux", linux)):
        safe = next((r for r in rows(d, "safe") if r["label"] == "pair"), None) if d.exists() else None
        if safe:
            steps = [r for r in rows(d, "capacity") if r["label"] == "pair" and r["generator_ok"]]
            bad = [r for r in steps if r["n"] == safe["first_failing"] and r["failed"]]
            good = [r for r in steps if r["n"] == safe["safe"] and r["passed"]]
            sides[host] = {"safe_calls": safe["safe"], "first_failing": safe["first_failing"], "failed_limits": bad[0]["failed"] if bad else [],
                           "peak_mb": round(max((r["peak_mb"] for r in good), default=0)), "cores_used": round(max((r["cores_used"] for r in good), default=0), 1),
                           "raw_sha256": sha256(d / "capacity.jsonl"), "git": chosen["git"] if host == "macos" and chosen.get("git") else rows(d, "meta")[0]["git"], "platform": rows(d, "meta")[0]["platform"]}
    data = {
        "stt": chosen and chosen["stt"], "tts": chosen and chosen["tts"], "voice": "marius (CC0)" if chosen and chosen["tts"] == "pocket-native" else None,
        "stt_processes_threads": chosen and chosen["stt_layout"], "tts_processes_threads": chosen and chosen["tts_layout"],
        "safe_calls": min(s["safe_calls"] for s in sides.values()) if sides else None,
        "macos": sides.get("macos"), "linux": sides.get("linux", "NOT RUN"),
        "hardware": "Apple M5 laptop, 10 cores, 16 GB (stand-in for the server)", "label": "SIMULATED",
        "host": host_now(), "excluded": ["vad", "smart_turn"]}
    (ROOT / "bench/results/capacity.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


def _threads(out):
    """Evidence for the limiter: the same clips get faster with more threads, so compute is what they wait for."""
    t = next((r for r in rows(out, "tune") if r["model"] == "nemotron-560ms"), None)
    return "" if not t else "In the tuning runs, nemotron-560ms went from " + " to ".join(f"{ms(v)} ms with {k}" for k, v in t["median_s"].items()) + " threads."


def write(out):
    quick = out.name == "quick"
    bad, safes = failed(out), {r["label"]: r for r in rows(out, "safe")}
    acc, L = rows(out, "accuracy"), []
    meta = rows(out, "meta")[0]
    L += [f"# Speech benchmark{' (QUICK: proves the stages work, choose nothing from it)' if quick else ''}", "",
          f"SIMULATED, {meta['date']}, {meta['platform']}, CPU only (every engine was asked for its CPU provider). Commit {meta['git'][:8]}{' with uncommitted changes' if meta['dirty'] else ''}. {', '.join(meta['versions'])}.",
          "The laptop stands in for the planned server (OVH VPS-4, 8 shared cores; its price is a 'from' price that may need a commitment).",
          "Capacity is an upper bound: voice activity detection and Smart Turn are not included. Voice clarity: NOT RUN until humans score it.", ""]
    if not quick:
        pick = choose_stt(out, {k[4:]: v for k, v in safes.items() if k.startswith("stt:")})
        tpick = choose_tts(out, {k[4:]: v for k, v in safes.items() if k.startswith("tts:")})
        cap = capacity_json(out, out.parent / "linux")
        L += ["## Result", "", f"- Speech to text: **{pick['chosen']}**. Most accurate: {pick['best']}. Statistically tied with it: {', '.join(pick['tied']) or '-'}. Of those, not significantly worse than {pick['clearest']} on real speakers: {', '.join(pick['good']) or '-'}.",
              "- Decision 12 alone, the rule before decision 26 changed it, would have chosen "
              + (f"{pick['decision_12_alone']}." if not pick["untested"] else f"by streams per server: NOT RUN for {', '.join(pick['untested'])}, which decision 26 rules out anyway."),
              f"- Text to speech: **{tpick['chosen']}** (provisional). Runner-up: {tpick['ranked'][1] if len(tpick['ranked']) > 1 else 'none eligible'}.",
              f"- Safe simultaneous calls for the pair: **{cap['safe_calls']}** (macOS {cap['macos'] and cap['macos']['safe_calls']}, "
              f"Linux container {cap['linux'] if isinstance(cap['linux'], str) else cap['linux']['safe_calls']}).", ""]
    names = [n for n in STT if any(r["model"] == n for r in acc)]
    L += ["## Speech to text: exact match, single pass", "", "Not the SPEC 12 after-readback gate. `say` is synthetic Indian English; Common Voice and digits are real speakers. Order and phone clips nearly all contain 'double', 'triple' or repeated digits, which is harder than everyday calls; plain numbers have none.", ""]
    body = []
    for n in names:
        line = [n]
        for cond in ("clean", "phone_noise"):
            for k in KINDS:
                v = [r["exact"] for r in acc if r["model"] == n and r["condition"] == cond and r["kind"] == k]
                line.append(f"{100 * np.mean(v):.0f}%" if v else "-")
        v = [r["exact"] for r in acc if r["model"] == n and r["condition"] == "phone_noise" and r["kind"] == "digit"]
        plain = [r["exact"] for r in acc if r["model"] == n and r["condition"] == "phone_noise" and r["kind"] == "plain"]
        body.append([*line, f"{100 * np.mean(v):.0f}%" if v else "-", f"{100 * np.mean(plain):.0f}%" if plain else "-"])
    L += [table(["Model", "Order clean", "Phone clean", "Name clean", "Order phone+noise", "Phone phone+noise", "Name phone+noise", "Real digits phone+noise", "Plain numbers phone+noise"], body), "",
          "## Speech to text: word error rate", ""]
    body = []
    for n in names:
        line = [n]
        for src in ("say", "common_voice"):
            for cond in ("clean", "phone", "noise", "phone_noise"):
                v = [r for r in acc if r["model"] == n and r["condition"] == cond and r["source"] == src]
                line.append(f"{100 * sum(r['wrong'] for r in v) / max(1, sum(r['words'] for r in v)):.1f}%" if v else "-")
        body.append(line)
    L += [table(["Model", *(f"{s} {c}" for s in ("say", "real") for c in ("clean", "phone", "noise", "phone+noise"))], body), "",
          "## Speech to text: time from last speech sample to final text", "",
          "End-of-turn detection is excluded: the harness says when the speech ended. Median of the runs, with the range, in ms. Limit: p95 500 ms.",
          f"Limiter: model compute. {_threads(out)}", ""]
    body = []
    for n in names:
        if n in bad:
            continue
        p50, p95, count, source, v50, r50 = latency(out, n)
        mem = next(r for r in rows(out, "memory") if r["model"] == n)
        body.append([n, spread(p50), spread(p95), count, f"{ms(v50)} / {ms(r50)}", source, f"{compute_per_second(out, 'latency', n):.3f}", mem["threads"], f"{mem['peak_mb']:.0f}"])
    L += [table(["Model", "p50", "p95", "n", "Check: virtual / real p50", "Used", "Compute s per audio s", "Threads", "Peak MB"], body), "", "## Odd inputs: text invented from no speech", ""]
    odd = rows(out, "odd")
    L += [table(["Model", "Digital silence", "Room noise", "Truncated file"], [[n, *(next((repr(r["heard"]) for r in odd if r["model"] == n and r["input"] == w), "-")
                for w in ("digital_silence", "room_noise", "truncated_file"))] for n in names]), "",
          "## Text to speech", "", "First audio is the first audible sample, leading silence trimmed (decision 17). Limit: p95 500 ms, no gaps.", ""]
    body = []
    for n in TTS:
        r = _tts(out, n)
        if not r or n in bad:
            continue
        runs = defaultdict(list)
        for x in r:
            runs[x["round"]].append(x["first_s"])
        cold = next(x["first_s"] for x in rows(out, "tts") if x["model"] == n and x["cold"])
        words = [x for x in rows(out, "words") if x["model"] == n]
        skipped = sorted({s for x in r for s in x["skipped"]})
        mem = next(x for x in rows(out, "memory") if x["model"] == n)
        body.append([n, spread([pct(v, 50) for v in runs.values()]), spread([pct(v, 95) for v in runs.values()]), len(r), ms(cold), f"{compute_per_second(out, 'tts', n):.3f}",
                     "yes" if all(x["streams"] for x in r) else "no", sum(x["underruns"] for x in r), ", ".join(skipped) or "none",
                     f"{100 * sum(w['wrong'] for w in words) / max(1, sum(w['words'] for w in words)):.0f}%", mem["threads"], f"{mem['peak_mb']:.0f}"])
    L += [table(["Engine", "p50 ms", "p95 ms", "n", "Cold ms", "Compute s per audio s", "Streams", "Gaps", "Words the engine skipped", "Words misheard back", "Threads", "Peak MB"], body), "",
          f"'Words misheard back' uses {', '.join(sorted({w['judge'] for w in rows(out, 'words')})) or 'no model'} as listener, so its own errors on names are included. It compares engines; it is not a clarity score. Listening to each missing word, which the prompt asks for, is NOT RUN: it needs a person.", ""]
    if bad:
        L += ["## FAILED", "", table(["Model", "Stage", "Error", "Expected"], [[n, r["stage"], str(r["error"])[:140].replace("|", "/"), "yes" if r["expected"] else "NO"] for n, r in bad.items()]), ""]
    L += ["## Capacity", "", "Real time, at least 100 timings a step. A count is safe only if it passes twice and the next step fails.",
          "'pair' runs whole calls through the product's own speech pool. It assumes a pause in 3 of 10 turns and a number in 1 of 4, which are guesses. The 'stt:' and 'tts:' rows are the benchmark's own loop, with nonstop talkers.",
          *([f"The pair was measured at commit {c['git'][:8]}."] if (c := (rows(out, 'chosen') or [{}])[-1]).get("git") else []), ""]
    body = []
    for host, d in (("macOS", out), ("Linux", out.parent / "linux")):
        for r in rows(d, "capacity") if d.exists() and (host == "macOS" or not quick) else []:
            lay = "+".join(f"{s[1]}x{s[2]}" for s in (r["stt"], r["tts"]) if s)
            body.append([host, r["label"], r["n"], lay, ms(r["stt_p95"]), ms(r["tts_p95"]), r["underruns"], f"{r['cores_used']:.1f}", f"{r['peak_mb']:.0f}",
                         "late generator, discarded" if not r["generator_ok"] else "pass" if r["passed"] else ", ".join(r["failed"])])
    L += [table(["Host", "Test", "Streams", "Processes x threads", "STT p95 ms", "TTS p95 ms", "Gaps", "Cores used", "Peak MB", "Result"], body), "", "## Raw files", ""]
    L += [f"- `{f.relative_to(ROOT)}` {sha256(f)}" for f in sorted(out.glob("*.jsonl")) if not f.stem.startswith("accuracy")]
    L += [f"- {len(list(out.glob('accuracy-*.jsonl')))} accuracy files, {len(acc)} rows", "", "Stage times: " + ", ".join(f"{r['stage']} {r['seconds']:.0f} s" for r in rows(out, "stages")), ""]
    path = ROOT / ("bench/out/quick/report.md" if quick else "docs/evidence/p0.2-speech-benchmark.md")
    path.write_text("\n".join(L))
    print("wrote", path.relative_to(ROOT))
