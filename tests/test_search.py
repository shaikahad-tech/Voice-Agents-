from tools.search_score import score


def test_search_meets_its_target():
    """Decision 53. The held-out half of tests/search_questions.toml."""
    rows = [r for r in score() if r["held"]]
    yes, no = [r["ok"] for r in rows if r["section"]], [r["ok"] for r in rows if not r["section"]]
    assert sum(yes) / len(yes) >= 0.85 and sum(no) / len(no) >= 0.80
