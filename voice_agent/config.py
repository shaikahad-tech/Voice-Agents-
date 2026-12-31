"""Settings, businesses and runtime text. Everything is checked once, at startup."""

import os
import re
import secrets
import tomllib
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from voice_agent.guards import MAX_CHARS, planted
from voice_agent.knowledge import Answer, Approved, Guide, Step
from voice_agent.understand import Intents

ROOT = Path(__file__).resolve().parent.parent
FIELD = re.compile(r"\{([a-z_]+)\}")


class ConfigError(Exception):
    pass


def fill(template: str, **values) -> str:
    """Fill {fields} in one pass, so braces inside a value are left alone."""

    def one(m):
        if m[1] not in values:
            raise ConfigError(f"no value for {{{m[1]}}}")
        return values[m[1]]

    return FIELD.sub(one, template)


@cache
def _intents(business: str) -> Intents | None:
    """The model trained for this business (tools/train_intents.py), if it has one."""
    path = ROOT / "businesses" / f"{business}.intents.npz"
    return Intents(path) if re.fullmatch(r"[a-z0-9_-]{1,40}", business) and path.exists() else None


@dataclass(frozen=True)
class Business:
    id: str
    name: str
    facts: str
    order_digits: tuple[int, int] = (4, 11)  # how short and how long an order number can be
    answers: tuple[Answer, ...] = ()  # approved, spoken word for word
    guides: tuple[Guide, ...] = ()
    hours: tuple[int, int] = (10, 19)  # for callbacks, India time
    closed: tuple[str, ...] = ()
    about: str = ""  # what the business does and what can be asked, spoken when a caller asks
    phone: str = ""  # the number customers call, digits with country code
    whatsapp: str = ""  # WhatsApp's phone number ID
    asks_area: bool = False  # it visits homes, so a ticket for a visit needs the area
    checks_orders: bool = True  # it can look an order up. A business that cannot must never ask a caller to prove one
    keep_days: dict = field(default_factory=dict)  # how long tickets and callbacks are kept, if not the usual time
    said_as: tuple[tuple[str, str], ...] = ()  # words the local voice gets wrong, and how to write them for it
    lines: tuple[tuple[str, str], ...] = ()  # this business's own wording for single fixed lines, merged over the shared opening file

    def said(self, text: str) -> str:
        """Whole words only: a business writing `AC = "A C"` must not mangle every word holding those letters."""
        for word, sound in self.said_as:
            text = re.sub(rf"\b{re.escape(word)}\b", sound.replace("\\", r"\\"), text)
        return text

    @property
    def approved(self) -> Approved:
        return Approved(self.answers, self.guides, self.facts, _intents(self.id))


def _on(raw: str) -> bool:
    if raw.lower() not in ("on", "off"):
        raise ValueError(raw)
    return raw.lower() == "on"


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8700
    session_secret: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    token_seconds: int = 60  # long enough to grant the microphone, short enough to be useless later
    tokens_per_minute: int = 20
    llm: str = "fake"  # or groq
    llm_model: str = "openai/gpt-oss-20b"
    llm_reasoning: str = "low"
    llm_url: str = ""  # filled in for the local fake
    llm_key: str = field(default="", repr=False)
    speech: str = "measured"  # the local models chosen in P0.2, "sarvam" (paid), or "fake"
    speech_key: str = field(default="", repr=False)
    speech_daily_rupees: float = 50.0  # Sarvam only: beyond this, new calls are told that the lines are busy
    prompt_version: str = "v5"
    opening_version: str = "v17"  # before v6: no lookups, tickets or guides. v1 has no number lines, which switches number capture off
    llm_limits: str = "10,100,8000,200000"  # Groq's free tier: requests a minute and a day, tokens a minute and a day. 0 means no limit
    safe_calls: int = 0  # for tests: overrides the measured capacity
    open_sessions: bool = False  # for tests: web calls beside a phone or WhatsApp channel
    operator_key: str = field(default="", repr=False)  # opens /metrics from another machine
    phone: bool = False  # Plivo. UNVERIFIED: see docs/channels.md
    whatsapp: bool = False  # WhatsApp Business Calling. UNVERIFIED: see docs/channels.md
    interruptions: bool = True  # off: the caller is not heard while the agent speaks, as in phase 1
    record_audio: bool = False
    keep_rejected_numbers: bool = False  # for tests with made-up numbers only: records also hold numbers the caller did not confirm
    max_call_s: int = 600
    warn_before_s: int = 60
    keep_days: int = 30  # how long turn records, which hold what callers said, are kept
    drain_s: int = 60  # how long SIGTERM waits for active calls
    records: Path = ROOT / "data/turns.jsonl"
    data: Path = ROOT / "data/business"  # one database per business
    flow: str = "desk"  # "desk": the call path in voice_agent/call.py. "agent": the Pipecat Flows path in voice_agent/flows/pipeline.py
    agent_model: str = "claude-haiku-5-5"  # the Anthropic model the agent flow uses

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        kw = {}
        for name, cast in (("HOST", str), ("PORT", int), ("LLM", str), ("LLM_MODEL", str), ("LLM_REASONING", str), ("SPEECH", str),
                           ("PROMPT_VERSION", str), ("OPENING_VERSION", str), ("MAX_CALL_S", int), ("WARN_BEFORE_S", int),
                           ("DRAIN_S", int), ("KEEP_DAYS", int),
                           ("TOKENS_PER_MINUTE", int), ("RECORDS", Path), ("DATA", Path),
                           ("LLM_LIMITS", str), ("SAFE_CALLS", int),
                           ("SPEECH_DAILY_RUPEES", float), ("PHONE", _on), ("WHATSAPP", _on), ("INTERRUPTIONS", _on),
                           ("KEEP_REJECTED_NUMBERS", _on), ("FLOW", str), ("AGENT_MODEL", str)):
            if raw := env.get(f"VOICE_{name}"):
                try:
                    kw[name.lower()] = cast(raw)
                except ValueError:
                    raise ConfigError(f"VOICE_{name} is not valid: {raw!r}") from None
        if secret := env.get("VOICE_SESSION_SECRET"):
            if len(secret) < 32:
                raise ConfigError("VOICE_SESSION_SECRET must be at least 32 characters")
            kw["session_secret"] = secret.encode()
        if key := env.get("VOICE_OPERATOR_KEY"):
            if len(key) < 24:
                raise ConfigError("VOICE_OPERATOR_KEY must be at least 24 characters")
            kw["operator_key"] = key
        s = cls(**kw, llm_key=env.get("GROQ_API_KEY", ""), speech_key=env.get("SARVAM_API_KEY", ""))
        if s.llm not in ("fake", "groq"):
            raise ConfigError(f"VOICE_LLM must be fake or groq, not {s.llm!r}")
        if s.llm == "groq" and not s.llm_key:
            raise ConfigError("VOICE_LLM is groq but GROQ_API_KEY is empty")
        if not re.fullmatch(r"\d+,\d+,\d+,\d+", s.llm_limits):
            raise ConfigError("VOICE_LLM_LIMITS must be four whole numbers separated by commas")
        if s.speech not in ("measured", "sarvam", "fake"):
            raise ConfigError(f"VOICE_SPEECH must be measured, sarvam or fake, not {s.speech!r}")
        if s.speech == "sarvam" and not s.speech_key:
            raise ConfigError("VOICE_SPEECH is sarvam but SARVAM_API_KEY is empty")
        if s.flow not in ("desk", "agent"):
            raise ConfigError(f"VOICE_FLOW must be desk or agent, not {s.flow!r}")
        if s.flow == "agent" and not anthropic_credential(env):  # never a silent fallback to the desk
            raise ConfigError("VOICE_FLOW is agent but no Anthropic credential was found: set ANTHROPIC_API_KEY, or sign in with `ant auth login`")
        if s.keep_days < 1:
            raise ConfigError("VOICE_KEEP_DAYS must be at least 1")
        if s.keep_rejected_numbers and (s.phone or s.whatsapp or not s.loopback):
            raise ConfigError("VOICE_KEEP_REJECTED_NUMBERS is for tests with made-up numbers. It cannot be used where real people can call")
        if not 0 < s.warn_before_s < s.max_call_s:
            raise ConfigError("VOICE_WARN_BEFORE_S must be between 0 and VOICE_MAX_CALL_S")
        return s

    @property
    def loopback(self) -> bool:
        return self.host in ("127.0.0.1", "::1", "localhost")


def anthropic_credential(env) -> bool:
    """Whether the Anthropic client could find a credential: a key or token in the environment, workload identity, or an
    `ant auth login` profile on disk. Only names and file existence are checked; no secret is read."""
    if env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN"):
        return True
    if env.get("ANTHROPIC_FEDERATION_RULE_ID") and env.get("ANTHROPIC_ORGANIZATION_ID") and (
            env.get("ANTHROPIC_IDENTITY_TOKEN") or env.get("ANTHROPIC_IDENTITY_TOKEN_FILE")):
        return True
    folder = Path(env["ANTHROPIC_CONFIG_DIR"]) if env.get("ANTHROPIC_CONFIG_DIR") else Path.home() / ".config" / "anthropic"
    profile = env.get("ANTHROPIC_PROFILE") or "default"
    return (folder / "active_config").is_file() or (folder / "configs" / f"{profile}.json").is_file()


def _machine(file, entry) -> str:
    if (name := entry.get("machine", "")) not in ("", "washer", "fridge", "ac"):
        raise ConfigError(f"{file}: {entry['id']}: machine must be washer, fridge or ac")
    return name


def _extras(file, data) -> dict:
    """The optional parts of a business file, checked. Takes them out of data."""
    def text(v, longest=MAX_CHARS):
        if not isinstance(v, str) or not v.strip() or len(v) > longest or planted(v):
            raise ConfigError(f"{file}: {str(v)[:60]!r} must be text of up to {longest} characters, and state facts, "
                              "not orders to the assistant")
        return v.strip()

    data.pop("sources", None)  # read by voice_agent.ingest
    said_as = data.pop("said_as", {})
    if not isinstance(said_as, dict) or not all(isinstance(v, str) and v.strip() for v in said_as.values()):
        raise ConfigError(f"{file}: said_as must give words and how to write them for the voice, such as {{ Kaveriya = \"Kahveri ya\" }}")
    own_lines = data.pop("lines", {})
    if not isinstance(own_lines, dict):
        raise ConfigError(f"{file}: lines must give a fixed line's name and this business's own wording for it, "
                          "such as { danger_next = \"...\" }")
    own_lines = {k: text(v) for k, v in own_lines.items()}  # which names exist, and their fields, are checked in load_script
    hours, closed = tuple(data.pop("hours", (10, 19))), tuple(data.pop("closed", ()))
    if len(hours) != 2 or not all(isinstance(h, int) for h in hours) or not 0 <= hours[0] <= hours[1] - 6 <= 18:
        raise ConfigError(f"{file}: hours must be two whole hours at least six apart, such as [10, 19]")
    if not set(closed) < {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}:
        raise ConfigError(f"{file}: closed must list weekdays, and leave one open")
    holidays = tuple(data.pop("holidays", ()))
    if not all(isinstance(d, str) and re.fullmatch(r"20\d\d-[01]\d-[0-3]\d", d) for d in holidays):
        raise ConfigError(f"{file}: holidays must be days such as 2027-01-15")
    closed += holidays
    try:
        answers = tuple(Answer(a["id"], tuple(text(q) for q in a["ask"]), text(a["say"]), _machine(file, a),
                               tuple(text(u) for u in a.get("unless", ()))) for a in data.pop("answers", ()))
        guides = tuple(Guide(g["id"], tuple(text(q) for q in g["ask"]), tuple(
            Step(text(s["say"]), text(s["check"], 60), s.get("later") is True, s.get("go_on") is True) for s in g["steps"]), _machine(file, g))
                       for g in data.pop("guides", ()))
    except (KeyError, TypeError) as e:
        raise ConfigError(f"{file}: an answer needs id, ask and say; a guide needs id, ask and steps, each with say and check ({e})") from None
    ids = [x.id for x in (*answers, *guides)]
    if len(set(ids)) != len(ids) or not all(x.ask for x in (*answers, *guides)) or not all(g.steps for g in guides):
        raise ConfigError(f"{file}: every answer and guide needs its own id, a way of asking, and guides need steps")
    about = text(data.pop("about"), 220) if "about" in data else ""
    phone, whatsapp = str(data.pop("phone", "")), str(data.pop("whatsapp", ""))
    if not re.fullmatch(r"(?:\d{10,15})?", phone) or not re.fullmatch(r"\d*", whatsapp):
        raise ConfigError(f"{file}: phone and whatsapp must be digits only, phone with its country code")
    keep = data.pop("keep_days", {})
    if not isinstance(keep, dict) or not set(keep) <= {"tickets", "callbacks"} or not all(
            isinstance(n, int) and 1 <= n <= 1100 for n in keep.values()):
        raise ConfigError(f"{file}: keep_days may set tickets and callbacks to whole numbers of days, such as {{ tickets = 90 }}")
    return {"said_as": tuple(said_as.items()), "lines": tuple(own_lines.items()), "asks_area": data.pop("asks_area", False) is True,
            "checks_orders": data.pop("checks_orders", True) is not False,
            "keep_days": keep, "about": about, "phone": phone, "whatsapp": whatsapp, "answers": answers, "guides": guides,
            "hours": hours, "closed": closed}


def load_businesses(folder: Path = ROOT / "businesses") -> dict[str, Business]:
    found = {}
    for path in sorted(folder.glob("*.toml")):
        data = tomllib.loads(path.read_text())
        digits = data.pop("order_digits", [4, 11])
        digits = [digits, digits] if isinstance(digits, int) else digits
        if len(digits) != 2 or not all(isinstance(n, int) for n in digits) or not 4 <= digits[0] <= digits[1] <= 11:
            raise ConfigError(f"{path.name}: order_digits must be a number, or a shortest and longest, from 4 to 11")
        more = _extras(path.name, data)
        if set(data) != {"id", "name", "facts"} or not all(isinstance(v, str) and v.strip() for v in data.values()):
            raise ConfigError(f"{path.name} must have id, name and facts, all non-empty text, "
                              "and may have order_digits, about, answers, guides, hours, closed, holidays, asks_area, checks_orders, "
                              "said_as, lines, "
                              "keep_days and sources")
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", data["id"]) or data["id"] in found:
            raise ConfigError(f"{path.name}: id must be unique and use only a-z, 0-9, - and _")
        if bad := planted(data["facts"]):
            raise ConfigError(f"{path.name}: write facts, not instructions to the assistant: {bad[0][:80]!r}")
        found[data["id"]] = Business(data["id"], data["name"].strip(), data["facts"].strip(), tuple(digits), **more)
    if not found:
        raise ConfigError(f"no business files in {folder}")
    return found


@dataclass(frozen=True)
class Script:
    """The words one business's calls use: the system prompt and every fixed line."""

    system: str
    disclosure: str  # which opening variant: transcribed, recorded or neither
    opening: str
    lines: dict[str, str]  # number_check keeps its {digits} field, filled during the call

    topics: dict[str, str] = field(default_factory=dict)
    statuses: dict[str, str] = field(default_factory=dict)

    @property
    def has_desk(self) -> bool:
        return "not_known" in self.lines

    @property
    def takes_keys(self) -> bool:
        """It has the lines for a callback request made only with keys."""
        return "busy" in self.lines

    @property
    def captures_numbers(self) -> bool:
        return "number_check" in self.lines


NUMBER_LINES = {"number_check", "number_yes_no", "number_retry", "number_wrong_length", "keypad_open", "keypad_thanks", "number_given_up"}


CALL_FIELDS = {f: "{" + f + "}" for f in ("digits", "status", "day", "topic", "first", "second", "window", "about")}  # filled during the call
KEYS_LINES = set("""busy speech_failed callback_keys_phone callback_keys_screen callback_no_keys callback_keys_wrong callback_keys_saved
callback_keys_failed callback_keys_none""".split())
DESK_LINES = set("""danger not_known info_unavailable person_offer guide_unclear guide_waiting guide_fixed guide_two_failed lookup_wait verify_order
verify_phone verify_failed verify_locked order_status order_status_no_day ticket_confirm ticket_done callback_phone callback_choice callback_confirm
callback_done write_cancelled write_failed write_unknown write_gave_up nothing_done goodbye""".split())


@cache
def _line_names(folder: Path) -> frozenset[str]:
    """Every fixed line any opening file has, so a business's own wording for a line nobody says is caught on an old version too."""
    return frozenset(k for p in folder.glob("opening.*.toml") for k in tomllib.loads(p.read_text())["lines"])


def load_script(business: Business, settings: Settings, folder: Path = ROOT / "prompts/runtime") -> Script:
    fixed = tomllib.loads((folder / f"opening.{settings.opening_version}.toml").read_text())
    for k, v in business.lines:  # a business replaces single lines and inherits the rest. Every check below then runs on its wording too
        if k not in _line_names(folder):
            raise ConfigError(f"{business.id}: lines.{k} is not a fixed line of any opening file in {folder.name}")
        if k in fixed["lines"]:  # an older opening file may not have the line at all, and then nobody says it for any business
            if set(FIELD.findall(v)) != set(FIELD.findall(fixed["lines"][k])):
                raise ConfigError(f"{business.id}: lines.{k} must use the same {{fields}} as opening.{settings.opening_version}.toml")
            fixed["lines"][k] = v
    # Transcripts are always stored, so "neither" is never true here and must never be said.
    disclosure = "recorded" if settings.record_audio else "transcribed"
    say = lambda text, **more: fill(text, business_name=business.name, call_notice=fixed["call_notice"][disclosure], **more)  # noqa: E731
    need = {"say_again", "llm_failed", "time_warning", "time_up"} | (NUMBER_LINES if NUMBER_LINES & set(fixed["lines"]) else set())
    need |= KEYS_LINES if "busy" in fixed["lines"] else set()
    need |= DESK_LINES | NUMBER_LINES if "not_known" in fixed["lines"] else set()
    missing = need - set(fixed["lines"])
    if missing:
        raise ConfigError(f"opening.{settings.opening_version}.toml has no {', '.join(sorted(missing))}")
    system = fill((folder / f"system.{settings.prompt_version}.md").read_text().strip(), business_name=business.name,
                  business_facts=business.facts, call_notice=fixed["call_notice"][disclosure])
    lines = {k: say(v, **CALL_FIELDS) for k, v in fixed["lines"].items()}
    for k in lines:  # other words for a line are chosen by code, so they must be able to stand in for it
        base = k.split("__")[0]
        if base != k and (not re.fullmatch(r".+__[23]", k) or base not in lines or "{" in lines[k] + lines[base]):
            raise ConfigError(f"opening.{settings.opening_version}.toml: {k} must be __2 or __3 of a line without fields filled during the call")
    return Script(system, disclosure, say(fixed["opening"][disclosure]), lines, fixed.get("topics", {}), fixed.get("statuses", {}))
