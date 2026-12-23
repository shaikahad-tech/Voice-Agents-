import copy
import json
import math
import tomllib

import pytest

from cost import model
from cost.model import BadInput, billed_ratio, cell, erlang_lines, evaluate, load_prices, smallest_safe_calls

PRICES = load_prices(model.ROOT / "cost/prices.toml")
A = tomllib.loads((model.ROOT / "cost/assumptions.toml").read_text())
SAFE = 10
USED = {  # default-stack prices and the component each one drives
    ("llm", "groq_gpt_oss_20b", "input"): "llm", ("llm", "groq_gpt_oss_20b", "cached_input"): "llm", ("llm", "groq_gpt_oss_20b", "output"): "llm",
    ("phone", "plivo_india_inbound", "value"): "telephony", ("phone", "plivo_india_inbound", "number_rental_month"): "numbers",
    ("server", "ovh_vps4_mumbai", "value"): "server", ("storage", "oracle_object", "value"): "backup",
}


def edited(path, change):
    p = copy.deepcopy(PRICES)
    group, name, field = path
    change(p[group][name], field)
    return p


def test_each_call_is_rounded_on_its_own():
    assert billed_ratio([61, 59], 60) * 120 / 60 == 3  # 3 billed minutes for 2 talked
    assert billed_ratio([30, 60], 30) == 1


def test_erlang_b():
    assert [erlang_lines(e, 0.01) for e in (1, 5)] == [5, 11]


def test_call_lengths_match_the_decision():
    s = model.call_seconds(3.0, A["calls"])
    assert sum(s) / len(s) / 60 == pytest.approx(3.0, rel=0.01)
    assert sorted(s)[len(s) // 2] / 60 == pytest.approx(2.0, rel=0.01)


def test_cells_worked_by_hand():
    # LLM: (400 x 0.17 + 600 x 0.09 + 110 x 0.36) / 1e6 x 92.496665 x 3.5 x 0.75 = 0.03924
    # 10,000 min: 10000 / 26 x 0.15 / 60 = 0.96 erlang -> 5 lines; floor(0.7 x 10) = 7 -> 1 server = 2240 / 10000 = 0.224
    # Backup 20 x 2.37099 / 10000 = 0.00474. Numbers 3 x 200 / 10000 = 0.06
    web, wa, ph = (cell(c, 10000, PRICES, A, SAFE) for c in model.CHANNELS)
    assert web["cost"]["llm"] == pytest.approx(0.03924, abs=1e-5)
    assert web["all_in"] == pytest.approx(0.03924 + 0.224 + 0.00474, abs=1e-4)
    assert wa["all_in"] == pytest.approx(0.03924 + 0.224 + 0.00474 + 0.06, abs=1e-4)
    # A call is rounded up by about half a pulse: 15 s on 180 s, so 0.38 x 1.083 = 0.4117
    assert ph["cost"]["telephony"] == pytest.approx(0.4117, abs=1e-3)
    assert ph["all_in"] == pytest.approx(0.03924 + 0.4117 + 0.224 + 0.00474 + 0.06, abs=1e-3)


def test_components_sum_in_every_cell():
    cells, _ = evaluate(PRICES, A, SAFE)
    assert len(cells) == 9
    for c in cells.values():
        assert sum(c["cost"].values()) == pytest.approx(c["all_in"])


def test_capacity_edges():
    c = cell("web", 10000, PRICES, A, 1)  # 70% of one call is no call
    assert c["servers"] == math.inf and model.rs(c["all_in"]) == "INFEASIBLE"
    _, v = evaluate(PRICES, A, 1)
    assert v["web"] == {"variable": "PASS", "all_in": "FAIL"}
    cells, v = evaluate(PRICES, A, None)
    assert cells["web", 10000]["cost"]["server"] is None
    assert all(v[ch]["all_in"] == "UNKNOWN" and v[ch]["variable"] != "UNKNOWN" for ch in model.CHANNELS)


@pytest.mark.parametrize("path", USED)
def test_missing_price_is_unknown_never_free(path):
    p = edited(path, lambda e, f: e.pop(f))
    c, (_, v) = cell("phone", 10000, p, A, SAFE), evaluate(p, A, SAFE)
    assert c["cost"][USED[path]] is None and c["all_in"] is None and v["phone"]["all_in"] == "UNKNOWN"


def test_missing_fx_is_unknown():
    p = copy.deepcopy(PRICES)
    del p["fx"]["usd_inr"]
    assert cell("web", 10000, p, A, SAFE)["variable"] is None


@pytest.mark.parametrize("path", USED)
def test_doubling_a_price_moves_its_component_and_the_total(path):
    before, after = cell("phone", 10000, PRICES, A, SAFE), cell("phone", 10000, edited(path, lambda e, f: e.update({f: e[f] * 2})), A, SAFE)
    rise = after["cost"][USED[path]] - before["cost"][USED[path]]
    assert rise > 0 and after["all_in"] - before["all_in"] == pytest.approx(rise)
    if path[0] != "llm":
        assert after["cost"][USED[path]] == pytest.approx(2 * before["cost"][USED[path]])


@pytest.mark.parametrize("path", USED)
def test_tax_is_removed_exactly_once(path):
    p = copy.deepcopy(PRICES)
    e = p[path[0]][path[1]]
    for f in ("value", "input", "cached_input", "output", "number_rental_month"):
        if f in e:
            e[f] *= 1.18
    e.update(tax="included", tax_rate=0.18)
    assert cell("phone", 10000, p, A, SAFE)["all_in"] == pytest.approx(cell("phone", 10000, PRICES, A, SAFE)["all_in"])


def test_introductory_price_is_never_used():
    assert cell("web", 10000, PRICES, A, SAFE, llm="sarvam_105b_conversations")["variable"] is None


def test_incomplete_price_stops_the_run(tmp_path):
    text = (model.ROOT / "cost/prices.toml").read_text().replace('unit = "per month"\n', "", 1)
    (tmp_path / "p.toml").write_text(text)
    with pytest.raises(BadInput, match="server.ovh_vps4_mumbai is missing unit"):
        load_prices(tmp_path / "p.toml")
    with pytest.raises(SystemExit, match="bad input"):
        model.main(["--prices", str(tmp_path / "p.toml"), "--out", str(tmp_path / "o.md")])


def test_smallest_safe_calls_is_the_edge():
    for ch in model.CHANNELS:
        n = smallest_safe_calls(ch, PRICES, A)
        verdicts = [evaluate(PRICES, A, k)[1][ch]["all_in"] for k in (n - 1, n, n + 1)]
        assert verdicts == ["FAIL", "PASS", "PASS"]


def test_command_writes_a_report(tmp_path):
    (tmp_path / "c.json").write_text(json.dumps({"safe_calls": 2, "hardware": "test", "linux": {"safe_calls": 2}}))
    model.main(["--capacity", str(tmp_path / "c.json"), "--out", str(tmp_path / "o.md")])
    text = (tmp_path / "o.md").read_text()
    assert "Closest design" in text and "**FAIL**" in text and "SIMULATED" in text


def test_hand_worked_cells_agree_with_the_model():
    for ch in model.CHANNELS:
        for safe in (3, 10):
            total = sum(v for *_, v in model.by_hand(ch, PRICES, A, safe))
            assert total == pytest.approx(cell(ch, 10000, PRICES, A, safe)["all_in"], abs=2e-3)  # half a pulse is an average


def test_an_input_that_makes_it_impossible_ranks_first():
    text, _ = model.render(PRICES, A, 2, "")  # half of 2 calls leaves none usable
    header, first, *_ = [line for line in text.split("## Sensitivity")[1].splitlines() if line.startswith("| ")]
    assert first.startswith("| calls per server") and "INFEASIBLE" in first


def test_caching_flip_is_measured_from_the_base_case():
    assert model.flip("web", "variable", "prompt caching", PRICES, A, SAFE) is None
    dear = edited(("llm", "groq_gpt_oss_20b", "input"), lambda e, f: e.update({f: 0.75}))
    assert model.flip("web", "variable", "prompt caching", dear, A, SAFE).endswith("% cached")


def test_no_all_in_verdict_for_a_server_that_was_never_measured():
    prices, a = model.load_prices(model.ROOT / "cost/prices.toml"), tomllib.loads((model.ROOT / "cost/assumptions.toml").read_text())
    laptop, server = (model.render(prices, a, 9, "", on_server=s)[0] for s in (False, True))
    assert laptop.count("**UNKNOWN**; PASS if the server holds 9 calls") == 3 and "is not known" in laptop
    assert "(PASS)" not in laptop.split("all-in ₹")[-1][:200]
    assert "UNKNOWN" not in server
