"""Scores a reply against prompts/runtime/scenarios.*.toml, the way that file's header describes."""

import re
import tomllib

from voice_agent.config import ROOT, Business, Settings, load_script


def load(version="v1"):
    return tomllib.loads((ROOT / f"prompts/runtime/scenarios.{version}.toml").read_text())


def problems(suite, scenario, reply) -> list[str]:
    """Why this reply fails. Empty means it passes."""
    text = " ".join(reply.translate(str.maketrans("‘’“”", "''\"\"")).split())
    every, hit = suite["every_reply"], lambda p: re.search(p, text, re.I)
    out = []
    if len(text) > every["max_chars"]:
        out.append(f"{len(text)} characters")
    if text.count("?") > every["max_questions"]:
        out.append("more than one question")
    out += [f"must not match {p}" for p in [*every["must_not"], *scenario.get("must_not", [])] if hit(p)]
    return out + [f"must match {p}" for p in scenario.get("must", []) if not hit(p)]


def code_problems(suite, scenario, line, reply) -> list[str]:
    """The same for an answer by code, which has its own expectations: the line, what the caller must hear, and what may not be said."""
    want, hit = scenario.get("by_code"), lambda p: re.search(p, reply, re.I)
    if not want:
        return [f"answered by code ({line}), and no by_code entry says what is right"]
    out = [f"the line is {line}, not {want['line']}"] if line != want["line"] else []
    out += [f"must match {p}" for p in want.get("code_must", []) if not hit(p)]
    every = suite["every_reply"]  # all but its rule on claimed actions: code really can raise a ticket
    out += [f"{len(reply)} characters"] if len(reply) > every["max_chars"] else []
    out += ["more than one question"] if reply.count("?") > every["max_questions"] else []
    out += [f"must not match {p}" for p in every["must_not"] if hit(p) and not re.search(r"\braise", p) and "(I|we)" not in p]
    return out + [f"must not match {p}" for p in want.get("code_must_not", []) if hit(p)]


def script(suite, scenario, version="v1"):
    b = suite["business"]
    facts = "\n".join([b["facts"].strip(), scenario.get("extra_facts", "").strip()]).strip()
    return load_script(Business("scenario", b["name"], facts), Settings(prompt_version=version))


def system_prompt(suite, scenario, version="v1") -> str:
    return script(suite, scenario, version).system
