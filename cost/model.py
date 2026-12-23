"""Rupee cost per conversation minute, by channel and monthly volume. `python -m cost.model`."""

import argparse
import json
import math
import tomllib
from pathlib import Path
from statistics import NormalDist

ROOT = Path(__file__).resolve().parent.parent
CHANNELS = ("web", "whatsapp", "phone")
COMPONENTS = ("llm", "telephony", "server", "backup", "numbers")
VARIABLE = ("llm", "telephony")
SAMPLES = 4000


class BadInput(Exception):
    pass


def load_prices(path):
    prices = tomllib.loads(Path(path).read_text())
    for group, entries in prices.items():
        for name, e in entries.items():
            need = ("value", "url", "read") if group == "fx" else ("currency", "unit", "tax", "url", "read")
            missing = [k for k in need if k not in e]
            if group != "fx" and e.get("tax") == "included" and "tax_rate" not in e:
                missing.append("tax_rate")
            if missing:
                raise BadInput(f"{group}.{name} is missing {', '.join(missing)}")
            if group != "fx" and e["tax"] not in ("excluded", "assumed excluded", "included"):
                raise BadInput(f"{group}.{name} has an unknown tax status: {e['tax']}")
    return prices


def inr(prices, group, name, field="value", usd_inr=None):
    """Rupees excluding tax, or None when the price is not recorded or is only introductory."""
    e = prices.get(group, {}).get(name)
    if e is None or field not in e or "expires" in e:
        return None
    rate = 1.0
    if e["currency"] != "INR":
        fx = prices.get("fx", {}).get(f"{e['currency'].lower()}_inr")
        if fx is None:
            return None
        rate = usd_inr if usd_inr and e["currency"] == "USD" else fx["value"]
    return e[field] * rate / (1 + e["tax_rate"] if e["tax"] == "included" else 1)


def erlang_lines(erlangs, blocking):
    """Smallest number of lines whose Erlang B blocking is at or below the limit."""
    b, n = 1.0, 0
    while b > blocking:
        n += 1
        b = erlangs * b / (n + erlangs * b)
    return n


def call_seconds(mean_minutes, a):
    """Evenly spaced quantiles of a lognormal. The spread comes from the base mean and median."""
    sigma = math.sqrt(2 * math.log(a["mean_minutes"] / a["median_minutes"]))
    mu = math.log(mean_minutes) - sigma**2 / 2
    return [60 * math.exp(mu + sigma * NormalDist().inv_cdf((i + 0.5) / SAMPLES)) for i in range(SAMPLES)]


def billed_ratio(seconds, pulse):
    """Billed time over talked time. Every call is rounded up on its own."""
    return sum(math.ceil(s / pulse) * pulse for s in seconds) / sum(seconds)


def total(parts):
    return None if any(p is None for p in parts) else sum(parts)


def cell(channel, minutes, prices, a, capacity, **over):
    """One channel carrying the whole monthly volume alone."""
    calls, llm, fixed, stack = a["calls"], a["llm"], a["fixed"], {**a["stack"], **{k: v for k, v in over.items() if k in a["stack"]}}
    get = lambda group, key: over.get(key, group[key])  # noqa: E731
    usd = over.get("usd_inr")

    cost = dict.fromkeys(COMPONENTS)
    rate = {f: inr(prices, "llm", stack["llm"], f, usd) for f in ("input", "cached_input", "output")}
    if prices.get("llm", {}).get(stack["llm"], {}).get("no_cache_price"):  # stated in prices.toml, never guessed from a gap
        rate["cached_input"] = rate["input"]
    if None not in rate.values():
        n_in, cached = get(llm, "input_tokens"), get(llm, "cached_share")
        reply = (n_in * (1 - cached) * rate["input"] + n_in * cached * rate["cached_input"] + get(llm, "output_tokens") * rate["output"]) / 1e6
        cost["llm"] = reply * get(llm, "replies_per_minute") * get(llm, "llm_share")

    per_billed = None
    if channel == "phone":
        p = prices.get("phone", {}).get(stack["phone"])
        r = inr(prices, "phone", stack["phone"])
        fee = 0.0 if p and p.get("streaming") == "included" else inr(prices, "phone", stack["phone"], "streaming_fee")
        if r is not None and fee is not None:
            ratio = billed_ratio(call_seconds(get(calls, "mean_minutes"), calls), over.get("pulse_seconds", p["pulse_seconds"]))
            cost["telephony"] = (r + fee) * ratio
            per_billed = r + fee
    elif channel == "whatsapp":
        cost["telephony"] = inr(prices, "whatsapp", "user_initiated")
    else:
        cost["telephony"] = 0.0  # WebRTC straight to our server; its bandwidth is inside the server quota

    erlangs = minutes / calls["busy_days"] * get(calls, "busy_hour_share") / 60
    lines = erlang_lines(erlangs, calls["blocking"])
    safe = over.get("safe_calls", capacity)
    servers = None
    if safe is not None:
        usable = math.floor(calls["admission"] * safe * over.get("safe_calls_scale", 1) + 1e-9)
        servers = math.ceil(lines / usable) if usable else math.inf
        month = inr(prices, "server", stack["server"])
        cost["server"] = None if month is None else servers * month / minutes
    gb = inr(prices, "storage", stack["backup"])
    cost["backup"] = None if gb is None else gb * fixed["backup_gb"] / minutes
    rent = inr(prices, "phone", stack["phone"], "number_rental_month")
    cost["numbers"] = 0.0 if channel == "web" else None if rent is None else rent * get(fixed, "numbers") / minutes
    return {"cost": cost, "variable": total([cost[c] for c in VARIABLE]), "all_in": total(cost.values()), "erlangs": erlangs, "lines": lines,
            "servers": servers, "per_billed_minute": per_billed}


def judge(value, limit):
    return "UNKNOWN" if value is None else "PASS" if value <= limit + 1e-12 else "FAIL"


def evaluate(prices, a, capacity):
    t = a["targets"]
    cells = {(ch, v): cell(ch, v, prices, a, capacity) for ch in CHANNELS for v in t["volumes"]}
    verdicts = {}
    for ch in CHANNELS:
        c = cells[ch, t["all_in_minutes"]]
        verdicts[ch] = {"variable": judge(c["variable"], t["variable"][ch]), "all_in": judge(c["all_in"], t["all_in"][ch])}
    return cells, verdicts


def smallest_safe_calls(ch, prices, a):
    """The number to confirm on the real server."""
    for n in range(1, 201):
        if judge(cell(ch, a["targets"]["all_in_minutes"], prices, a, n)["all_in"], a["targets"]["all_in"][ch]) == "PASS":
            return n
    return None


SCALARS = {"call length": ("calls", "mean_minutes"), "replies per minute": ("llm", "replies_per_minute"), "busy-hour share": ("calls", "busy_hour_share"),
           "number count": ("fixed", "numbers")}


def flip(ch, target, name, prices, a, capacity):
    """Where the verdict changes between a tenth and ten times the base value, or None."""
    base_fx = prices["fx"]["usd_inr"]["value"]

    def at(k):
        if name in SCALARS:
            group, key = SCALARS[name]
            over = {key: a[group][key] * k}
        elif name == "exchange rate":
            over = {"usd_inr": base_fx * k}
        elif name == "tokens per reply":
            over = {"input_tokens": a["llm"]["input_tokens"] * k, "output_tokens": a["llm"]["output_tokens"] * k}
        elif name == "calls per server":
            over = {"safe_calls_scale": k}
        else:
            over = {"cached_share": min(a["llm"]["cached_share"] * k, 1.0)}
        return cell(ch, a["targets"]["all_in_minutes"], prices, a, capacity, **over)[target]

    limit, base = a["targets"][target][ch], judge(at(1.0), a["targets"][target][ch])
    if base == "UNKNOWN":
        return "UNKNOWN"
    ks = sorted((10 ** (i / 100) for i in range(-100, 101)), key=lambda k: abs(math.log10(k)))
    k = next((k for k in ks if judge(at(k), limit) != base), None)
    if k is None:
        return None
    if name in SCALARS:
        group, key = SCALARS[name]
        return f"{a[group][key] * k:.3g}"
    if name == "exchange rate":
        return f"{base_fx * k:.0f}"
    if name == "prompt caching":
        return f"{100 * min(a['llm']['cached_share'] * k, 1.0):.0f}% cached"
    return f"{k:.2f}x base"


def closest_design(ch, target, prices, a, capacity):
    """Cheapest recorded server, phone provider and LLM for a failing target."""
    options = [{"server": s, "phone": p, "llm": m} for s in prices.get("server", {}) for p in prices.get("phone", {}) for m in prices.get("llm", {})]
    done = [(cell(ch, a["targets"]["all_in_minutes"], prices, a, capacity, **o)[target], o) for o in options]
    return min((d for d in done if d[0] is not None), key=lambda d: d[0], default=None)


def rs(x):
    return "UNKNOWN" if x is None else "INFEASIBLE" if x == math.inf else f"{x:.4f}"


def table(head, body):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(str, r)) + " |" for r in body), ""]


def by_hand(ch, prices, a, capacity):
    """The 10,000 minute cell written out as sums, worked separately from cell(). A test checks that the two agree."""
    p, fx = prices, prices["fx"]["usd_inr"]["value"]
    m, c, f, llm = a["targets"]["all_in_minutes"], a["calls"], a["fixed"], p["llm"][a["stack"]["llm"]]
    fresh, cached = a["llm"]["input_tokens"] * (1 - a["llm"]["cached_share"]), a["llm"]["input_tokens"] * a["llm"]["cached_share"]
    steps = [("LLM", f"({fresh:.0f} * {llm['input']} + {cached:.0f} * {llm['cached_input']} + {a['llm']['output_tokens']} * {llm['output']}) / 1e6 * {fx} "
                     f"* {a['llm']['replies_per_minute']} * {a['llm']['llm_share']}")]
    if ch == "phone":
        q = p["phone"][a["stack"]["phone"]]
        steps.append(("Telephony: a call runs on average half a pulse past its last full pulse", f"{q['value']} * (1 + {q['pulse_seconds']} / 2 / {60 * c['mean_minutes']:.0f})"))
    usable = math.floor(c["admission"] * capacity + 1e-9)
    if usable:
        lines = cell(ch, m, prices, a, capacity)["lines"]
        steps.append((f"Server: {lines} calls at once, {usable} usable per server", f"{math.ceil(lines / usable)} * {p['server'][a['stack']['server']]['value']} / {m}"))
    steps.append(("Backup", f"{f['backup_gb']} * {p['storage'][a['stack']['backup']]['value']} / {m}"))
    if ch != "web":
        steps.append(("Numbers", f"{f['numbers']} * {p['phone'][a['stack']['phone']]['number_rental_month']} / {m}"))
    return [(what, sum_, eval(sum_, {"__builtins__": {}})) for what, sum_ in steps]  # the strings are built above from checked numbers


def render(prices, a, capacity, cap_note, on_server=True):
    """on_server: capacity was measured on the kind of server that is priced. If not, no all-in verdict is given for it."""
    cells, verdicts = evaluate(prices, a, capacity)
    t, m = a["targets"], a["targets"]["all_in_minutes"]
    out = ["# Cost model", "", f"SIMULATED: prices are real and dated, usage is assumed. {cap_note}", "",
           "Rupees per minute of conversation, excluding tax and human transfer legs. Each cell treats its channel as carrying the whole volume alone.", "",
           "## Verdicts", ""]
    body = []
    for ch in CHANNELS:
        c, v = cells[ch, m], verdicts[ch]
        body.append([ch, rs(c["variable"]), t["variable"][ch], f"**{v['variable']}**", rs(c["all_in"]), t["all_in"][ch], f"**{v['all_in']}**" if on_server or not capacity else f"**UNKNOWN**; {v['all_in']} if the server holds {capacity} calls", smallest_safe_calls(ch, prices, a) or "none"])
    out += table(["Channel", "Variable", "Limit", "Verdict", f"All-in at {m:,} min", "Limit", "Verdict", "Smallest safe_calls that passes all-in"], body)
    if capacity and not on_server:
        out += [f"**The all-in cost of a rented server is not known.** Every all-in figure below assumes that it holds the {capacity} calls measured on the laptop. An early Linux run in Docker, before the voice engine's eight-bit mode, could not hold 9 calls (decisions 47 and 48). While the Mac is the host there is no rent to pay, and that case is not modelled.", ""]
    out += ["`safe_calls` is the measured number of calls one server can hold; only 70% of it is used. It excludes voice activity detection and Smart Turn, and must be confirmed on the real server, whose 8 shared cores may be slower than the laptop.", ""]
    for ch in CHANNELS:
        for target in ("variable", "all_in"):
            if verdicts[ch][target] == "FAIL":
                c = cells[ch, m]["cost"]
                worst = max((k for k in (VARIABLE if target == "variable" else COMPONENTS)), key=lambda k: c[k] or 0)
                near = closest_design(ch, target, prices, a, capacity)
                out += [f"- {ch} {target} FAILS mainly on {worst}. Closest design from recorded prices: {near and near[1]} at ₹{near and rs(near[0])}.", ""]
    out += ["## Every cell", ""]
    out += table(["Channel", "Minutes", *COMPONENTS, "Variable", "All-in", "Busy-hour erlangs", "Calls at once", "Servers"],
                 [[ch, f"{v:,}", *(rs(c["cost"][k]) for k in COMPONENTS), rs(c["variable"]), rs(c["all_in"]), f"{c['erlangs']:.2f}", c["lines"], c["servers"] if c["servers"] is not None else "UNKNOWN"]
                  for (ch, v), c in cells.items()])
    ph, ph60 = cells["phone", m], cell("phone", m, prices, a, capacity, pulse_seconds=60)
    out += [f"Phone per billed minute: ₹{rs(ph['per_billed_minute'])}. At a 60 s pulse (Plivo's generic page) phone variable is ₹{rs(ph60['variable'])} ({judge(ph60['variable'], t['variable']['phone'])}) and all-in ₹{rs(ph60['all_in'])} ({judge(ph60['all_in'], t['all_in']['phone']) if on_server or not capacity else 'UNKNOWN: capacity was not measured on a rented server'}).", "",
            f"## Sensitivity at {m:,} minutes, one input at a time", ""]
    body = []
    for name, (low, high) in a["sensitivity"].items():
        lo, hi = ([cell(ch, m, prices, a, capacity, **o) for ch in CHANNELS] for o in (low, high))
        known = [(x["all_in"], h["all_in"]) for x, h in zip(lo, hi, strict=True) if None not in (h["all_in"], x["all_in"])]
        swing = max((math.inf if math.inf in pair else abs(pair[1] - pair[0]) for pair in known), default=0)  # making it impossible is the largest effect
        flips = [f"{ch} {tg.replace('_', '-')}: {f}" for ch in CHANNELS for tg in ("variable", "all_in") if (f := flip(ch, tg, name, prices, a, capacity)) and f != "UNKNOWN"]
        body.append((swing, [name, *(f"{rs(x['all_in'])} / {rs(h['all_in'])}" for x, h in zip(lo, hi, strict=True)), f"{rs(lo[2]['variable'])} / {rs(hi[2]['variable'])}", "; ".join(flips) or "none within 0.1x to 10x"]))
    out += table(["Input (low / high), largest effect first", "Web all-in", "WhatsApp all-in", "Phone all-in", "Phone variable", "Value where a verdict flips"], [b for _, b in sorted(body, key=lambda x: -x[0])])
    if capacity:
        out += [f"## One cell per channel, worked by hand ({m:,} minutes)", ""]
        for ch in CHANNELS:
            steps = by_hand(ch, prices, a, capacity)
            out += [f"**{ch}**", "", *(f"- {what}: `{sum_}` = {v:.4f}" for what, sum_, v in steps), f"- Total {sum(v for *_, v in steps):.4f}. Model: {rs(cells[ch, m]['all_in'])}.", ""]
    used = [("llm", a["stack"]["llm"]), ("phone", a["stack"]["phone"]), ("whatsapp", "user_initiated"), ("server", a["stack"]["server"]), ("storage", a["stack"]["backup"])]
    out += ["## Prices used", ""]
    out += table(["Price", "Tax", "Read", "Source"], [[f"{g}.{n}", prices[g][n]["tax"], prices[g][n]["read"], prices[g][n]["url"]] for g, n in used if n in prices.get(g, {})])
    out += ["Tax status was assumed for: " + (", ".join(f"{g}.{n}" for g, n in used if prices.get(g, {}).get(n, {}).get("tax") == "assumed excluded") or "none") + ".",
            "The OVH price is a 'from' price that may need a commitment. No free tier, trial credit or introductory price is used.", ""]
    return "\n".join(out), verdicts


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--prices", default=ROOT / "cost/prices.toml")
    p.add_argument("--assumptions", default=ROOT / "cost/assumptions.toml")
    p.add_argument("--capacity", default=ROOT / "bench/results/capacity.json")
    p.add_argument("--out", default=ROOT / "docs/evidence/p0.3-cost-model.md")
    args = p.parse_args(argv)
    try:
        prices, a = load_prices(args.prices), tomllib.loads(Path(args.assumptions).read_text())
        cap = json.loads(Path(args.capacity).read_text()) if Path(args.capacity).exists() else {}
        safe = cap.get("safe_calls")
        note = "Capacity has not been measured, so server cost is UNKNOWN." if safe is None else f"Capacity: {safe} safe calls per server, measured on {cap.get('hardware', 'an unnamed machine')}."
        text, _ = render(prices, a, safe, note, isinstance(cap.get("linux"), dict))
    except (BadInput, tomllib.TOMLDecodeError, json.JSONDecodeError, KeyError) as e:
        raise SystemExit(f"bad input: {e}") from None
    Path(args.out).write_text(text)
    print(text)


if __name__ == "__main__":
    main()
