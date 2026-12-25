"""What the business approved: ready answers, step-by-step guides, and which passages fit a question. No LLM and no I/O here."""

import math
import re
from dataclasses import dataclass, field
from enum import Enum, auto

STOP = set("""a about actually also am an and any are as at be been being but by can could did do does for from get give going got had has have hello happen happens shop store office company business
hey hi how i if in into is it its just know let like long many may me mean might more my near need now of ok okay on or our out people please question say see should
so some sir madam take takes tell than thank thanks that the their them then there these they thing this those to too um uh us very want was we well were what
whats when where which who will with would yes you your""".split())
SAME = {  # different words for one thing, and common mishearings
    "timing": "open", "hour": "open", "opening": "open", "close": "open", "closed": "open", "closing": "open", "shut": "open",
    "cost": "price", "charge": "price", "rate": "price", "fee": "price", "much": "price", "rupee": "price", "tariff": "price",
    "wifi": "internet", "net": "internet", "broadband": "internet", "connection": "internet", "fridge": "refrigerator", "ac": "aircon",
    "conditioner": "aircon", "washer": "washing", "address": "location", "located": "location", "deliver": "delivery", "shipping": "delivery",
    "ship": "delivery", "guarantee": "warranty", "cod": "cash", "fix": "repair", "mend": "repair", "refund": "return", "exchange": "return",
    "shift": "move", "relocate": "move", "reschedule": "move", "postpone": "move", "paid": "pay", "payment": "pay", "bought": "buy", "broke": "broken", "upgrade": "faster",
    "annual": "yearly", "year": "yearly", "genuine": "original", "pack": "packing", "damage": "broken", "slow": "slower", "refill": "gas", "filling": "gas", "sundays": "sunday", "setup": "install", "failed": "work", "down": "work", "dead": "work", "installation": "install", "installing": "install",
}
ACCOUNT = re.compile(r"\b(?:my|our) (?:\w+ )?(?:order|bill|account|complaint|ticket|booking|refund|payment|delivery|parcel|repair|plan|visit|technician)\b", re.I)
EARLIER = re.compile(r"\b(?:earlier|again|last time|you said|you told|same one|that one|the other one|instead)\b", re.I)
NEGATED = re.compile(r"\b(?:not|no|never|without|except|\w+n't|dont|cannot)\b", re.I)
QUESTION = re.compile(r"\b(?:what|when|where|which|who|how|is|are|do|does|can|will|should|tell me|or not)\b", re.I)
TROUBLE = re.compile(r"\b(?:not|no|\w+n't|down|dead|fail\w*|stuck|stop\w*|problem|issue|warm|hot)\b", re.I)
SERVE, LEAD = 0.72, 0.15  # how close a question must be to an approved one, and how far ahead of the next answer
FOUND = 0.42  # share of the question's meaning a passage must hold; below it, the answer is "I don't know"


def _root(word: str) -> str:
    """Cuts the common endings, so "changing", "changes" and "change" are one word."""
    for end, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("s", "")):
        if word.endswith(end) and len(word) - len(end) >= 3 and not word.endswith("ss"):
            word = word[: -len(end)] + keep
            break
    if len(word) > 3 and word[-1] == word[-2] and word[-1] not in "ls":  # stopp, wrapp
        word = word[:-1]
    return word.removesuffix("e") if len(word) > 3 else word


SAME = {_root(k): _root(v) for k, v in SAME.items()}


def stem(word: str) -> str:
    root = _root(word.removesuffix("'s"))
    return SAME.get(root, root)


def terms(text: str) -> list[str]:
    words = re.findall(r"[a-z]+(?:'[a-z]+)?|\d+", text.lower().replace("’", "'").replace("wi-fi", "wifi"))
    return [stem(w) for w in words if w not in STOP]


ASKS_HERE = re.compile(  # this piece of a turn opens as a question of its own, once the fillers in front of it are passed
    r"^\W*(?:(?:and|so|also|then|but|ok|okay|now|well|please|kindly|sir|madam|uh|um|hmm|hello|hi)\W+)*"
    r"(?:what|when|where|which|who|whose|why|how|is|are|was|were|do|does|did|can|could|will|would|should|shall|may|tell me)\b", re.I)


def asked(question: str) -> list[str]:
    """The pieces of a turn that ask something of their own: a sentence, or one clause of a sentence that asks several things.

    A caller says who they are before they ask. "I am a home nurse, my patient needs physiotherapy. What timing is the
    physiotherapy department?" asks one thing, and the introduction is none of it. "What is the intensive care charge per
    day, and how much advance has to be paid at admission?" asks two, and the sheet holds an answer to each.
    """
    parts = re.split(r"(?<=[a-z][.!?])\s+|,\s+", question)
    return [p for p in parts if len(terms(p)) >= 2 and (p.rstrip().endswith("?") or ASKS_HERE.match(p))]


class Weights:
    """Rare words say more about what is meant. A word the business never uses weighs most, so it counts against a match."""

    def __init__(self, texts):
        docs = [set(terms(t)) for t in texts]
        self._n, self._seen = len(docs), {}
        for d in docs:
            for w in d:
                self._seen[w] = self._seen.get(w, 0) + 1

    def knows(self, word) -> bool:
        return word in self._seen

    def __call__(self, words) -> float:
        return sum(math.log(1 + (self._n + 1) / (self._seen.get(w, 0) + 0.5)) for w in words)


@dataclass(frozen=True)
class Answer:
    id: str
    ask: tuple[str, ...]
    say: str
    machine: str = ""  # only about this one: a key of MACHINES
    unless: tuple[str, ...] = ()  # with one of these words the question is another one: "window AC fitting" is not split AC fitting

    def fits(self, said: str) -> bool:
        """Nothing in the question says that this approved answer would be about something else."""
        return not another_machine(said, self.machine) and not (self.unless and re.search(
            rf"\b(?:{'|'.join(re.escape(u) for u in self.unless)})s?\b", said, re.I))


@dataclass(frozen=True)
class Step:
    say: str
    check: str  # the question asked after it
    later: bool = False  # it shows a result only after the call
    go_on: bool = False  # preparation: "yes" leads to the next step, and does not mean that the fault is gone


@dataclass(frozen=True)
class Guide:
    id: str
    ask: tuple[str, ...]
    steps: tuple[Step, ...]
    machine: str = ""


MACHINES = {
    "washer": re.compile(r"\b(?:washing|washer|washing machine|dryer)\b", re.I), "fridge": re.compile(r"\b(?:fridge|refrigerator|freezer|frij)\b", re.I),
    "ac": re.compile(r"\b(?:ac|a c|a\.c\.|air ?con\w*|air conditioners?|cooler|split)\b", re.I),
    "other": re.compile(r"\b(?:tv|television|microwave|oven|mixer|grinder|geyser|heater|water purifier|dish ?washer|fan|car|generator|laptop|printer|chimney|stove)\b", re.I)}


HEALTH = re.compile(  # whether something may still be eaten, drunk or taken: no repair guide answers that, and nobody here may guess it
    r"\b(?:insulin|vaccines?|medicines?|breast ?milk|baby milk)\b|\b(?:safe|okay|ok|fine|clean|good) (?:to|for) (?:eat|drink|drinking|eating)\b|\b(?:drinks?|drinking|eats?|eating|ate|drank) (?:the |this |that |it|some )", re.I)


OTHER_BUSINESS = re.compile(  # an appointment or a ticket somewhere else
    r"\b(?:doctor|dentist|hospital|clinic|visa|passport|embassy|flight|train|bus|movie|cinema|concert|salon|parlour|school|college|exam)(?:'s)?(?: \w+){0,2} (?:appointments?|tickets?|visit|booking|slot|timings?)\b", re.I)


def another_machine(said: str, machine: str) -> bool:
    """They name a machine, and it is not this one: "a rotten smell from the fridge" never starts the air conditioner's steps."""
    named = {m for m, pattern in MACHINES.items() if pattern.search(said)}
    return bool(machine and named and machine not in named)


def _likeness(weights, question, ask) -> float:
    q, a = set(terms(question)), set(terms(ask))
    total = weights(q) + weights(a)
    return 2 * weights(q & a) / total if total and q else 0.0


class Approved:
    def __init__(self, answers: tuple[Answer, ...], guides: tuple[Guide, ...], facts: str = "", intents=None):
        """intents(text) -> name or None: a trained model (voice_agent.understand). Without one, only the wording is compared."""
        self._intents = intents
        self.answers, self.guides = answers, guides
        self.says = tuple(a.say for a in answers)  # every answer the business approved: a figure in one of them is not invented
        self._weights = Weights([" ".join(x.ask) for x in (*answers, *guides)] + facts.splitlines())

    def _best(self, question, entries):
        scored = sorted(((max(_likeness(self._weights, question, a) for a in e.ask), e) for e in entries), key=lambda x: -x[0])
        if not scored or scored[0][0] < SERVE or len(scored) > 1 and scored[0][0] - scored[1][0] < LEAD:
            return None
        return scored[0][1]

    def danger(self, said: str, least=0.0) -> bool:
        return self._intents is not None and self._intents.danger(said, least)

    def likely(self, said: str) -> list[str]:
        """Approved answers that may fit, for the LLM to read, when none is sure enough to be spoken as it is."""
        names = self._intents.likely(said) if self._intents else []
        return [a.say for n in names for a in self.answers if a.id == n and a.fits(said)]

    def near_miss(self, said: str) -> bool:
        """It asks about something close to an approved answer that is known not to fit: the price of window AC fitting. Nobody may guess it."""
        if self._intents and HEALTH.search(said) and any(m.search(said) for m in MACHINES.values()):
            return True
        if len(asked(said)) > 1:
            return False  # they ask two things at once, and one answer's "unless" word is the other's own question, not a twist on it
        names = self._intents.likely(said) if self._intents else []
        by_words = self._best(said, self.answers) if self._intents else None
        return any(a.id == n and not a.fits(said) for n in names[:1] for a in self.answers) or self._intents is not None and any(
            a.id == n and p >= 0.02 and a.unless and not a.fits(said) for p, n in self._intents.scores(said)[:2] for a in self.answers) or by_words is not None and not by_words.fits(said)

    def request(self, said: str) -> str | None:
        """Something they want done, such as "move_visit", if the trained model is sure of it."""
        name = self._intents(said) if self._intents and not OTHER_BUSINESS.search(said) else None
        return None if name is None or any(name == x.id for x in (*self.answers, *self.guides)) else name

    def _trained(self, said, entries):
        """(entry, whether the model has decided). Sure of something else, it also stops a match by wording alone."""
        if self._intents and self._intents.scores(said)[0] >= (0.6, "") and self._intents.scores(said)[0][1] == "none":
            return None, True  # sure that nothing here fits: no match by wording either ("how much for the stand" is no standing water)
        name = self._intents(said) if self._intents else None
        return next((e for e in entries if e.id == name and not another_machine(said, e.machine)), None), name is not None

    def answer(self, question: str) -> Answer | None:
        """Only a clear match. Anything about this caller's own business, or with a twist the approved question lacks, is left alone."""
        if self._intents and OTHER_BUSINESS.search(question):
            return None
        found, decided = self._trained(question, self.answers)
        if decided:  # an answer is spoken as it is only when the model is very sure, else the LLM reads it (likely)
            return found if found and found.fits(question) and self._intents.surely(question) else None
        whole = question
        question = re.sub(r",?\s*\b(?:or (?:not|no)|no)\s*(?=\W*$)", "", question, flags=re.I)  # "is it free or not?", "you are open, no?"
        if ACCOUNT.search(question) or EARLIER.search(question) or question.count("?") > 1:
            return None
        found = self._best(question, self.answers)
        if not found and "." in question or question.count("?") == 1:  # "The bed, you will fix it. Is assembly free?": the sentence that asks
            parts = [p for p in re.split(r"(?<=[a-z][.!?])\s+", question) if len(terms(p)) >= 2 and (p.endswith("?") or QUESTION.search(p))]
            found = found or next((f for p in reversed(parts) if (f := self._best(p, self.answers))), None)
        if found and (not found.fits(whole) or NEGATED.search(question) and not any(NEGATED.search(a) for a in found.ask)):
            return None  # fits: judged on all they said, as "I have a window AC. How much for fitting it?" says it in the first half
        return found

    def guide(self, problem: str) -> Guide | None:
        if HEALTH.search(problem):
            return None
        found, decided = self._trained(problem, self.guides)
        if decided:
            return found
        if (found := self._best(problem, self.guides)) and not another_machine(problem, found.machine):
            return found
        # "Internet is not working since two days, what are you people doing": the whole approved phrase is there, with more around it.
        said = set(terms(problem))
        held = [g for g in self.guides if not another_machine(problem, g.machine) and TROUBLE.search(problem) and any(len(a := set(terms(ask))) >= 2 and a <= said for ask in g.ask)]
        return held[0] if len(held) == 1 else None


class Heard(Enum):
    FIXED = auto()
    FAILED = auto()
    WAIT = auto()  # still doing it
    REPEAT = auto()
    STOP = auto()
    OTHER = auto()  # something else: perhaps a question
    UNCLEAR = auto()


_REPEAT = re.compile(r"\b(?:repeat|say (?:that|it) again|once more|come again|what was that|didn't (?:catch|hear|get) (?:that|you))\b", re.I)
_WAIT = re.compile(r"\b(?:wait|hold on|one (?:minute|moment|second|sec)|just a (?:minute|moment|second|sec)|not yet|still doing|let me (?:check|try|see|do)|checking|trying)\b", re.I)
_WAITING = re.compile(r"\bstill (?:doing|checking|trying|cleaning|wiping|emptying|melting|running|waiting)\b", re.I)
_STOP = re.compile(r"\b(?:stop|leave it|forget it|never ?mind|enough|don't want to|can't do (?:this|that|it)|not able to do)\b", re.I)
_FAILED = re.compile(
    r"\b(?:still (?:not|no|the same|same|dead|nothing|off|leaking|red)|(?:not|isn't|doesn't|does not|didn't|did not|won't|never|no longer) "
    r"(?:\w+ ){0,2}(?:work|working|worked|help|helped|start|starting|started|fixed|cooling|cool|drain|draining|come|coming|change|changed|solve|solved)"
    r"|no (?:change|use|luck|difference|improvement)|same (?:problem|issue|thing)|nothing (?:happened|changed|is happening)|failed)\b", re.I)
_NOT_YET = re.compile(  # looks like good news, and is not
    r"\bstill\b|\bnot (?:\w+ )?(?:gone|better|on|cold|quiet|quieter|steady|stopped|melted|dry|clean|cooling|starting|spinning|filling)\b"
    r"|\bno (?:water|cold|cool|air|cooling)(?: air)?(?: is| was)? (?:coming|there|inside|at all)\b", re.I)
_FIXED = re.compile(
    r"\b(?:(?:it's|it is|its|now|is|that|internet|machine|everything)(?: is|'s)? (?:\w+ ){0,2}(?:working|fixed|running|fine|cooling|draining|okay|good|solved)"
    r"|(?:it's|it is|now|is|much|little|bit)(?: \w+){0,2} (?:quiet|quieter|better|steady|dry|cold|colder|starting|spinning|filling)\b(?! (?:the|my|and off))"
    r"|(?:smell|leak|leaking|dripping|noise|shaking|sound|ice)(?: \w+){0,3} (?:gone|stopped|melted|over)|no water(?: is)? (?:dripping|leaking)|(?:no|not any) (?:more )?(?:leak\w*|smell|noise|sound|drip\w*|shaking)(?: \w+){0,3}"
    r"|(?:not|isn't) (?:leaking|dripping|shaking|smelling)(?: any ?more| now)?"
    r"|(?:it|that) (?:worked|works|helped|started|fixed it)|problem (?:is )?(?:solved|gone|fixed)|working (?:now|again|fine)|working\W+working|(?:it's|it is|water is) (?:going|draining)(?: down| now| out)?|(?:it |has |is )?drained)\b", re.I)
_DOUBT = re.compile(r"\b(?:maybe|perhaps|not sure|i think|don't know|can't tell|no idea)\b", re.I)
_YES, _NO = re.compile(r"^\W*(?:yes|yeah|yep|ya|haan|ha|yup)\b", re.I), re.compile(r"^\W*(?:no|nope|nah|nahi|nahin)\b", re.I)


_WANTS = re.compile(r"\b(?:water coming|cooling|cold|starting|switching on|draining|filling|come on)\b", re.I)  # the question hopes for something to be there
_STOPS = re.compile(r"\b(?:stopped|gone|dripping|leak\w*|quiet\w*|steady|melted|smell|dry)\b", re.I)  # or for something to be over
_NONE = re.compile(r"\b(?:no (?:\w+ )?(?:water|air|cooling|light|power)|nothing(?: is)?(?: coming| there)?|(?:water|air|cooling|it|machine)(?: \w+){0,2} (?:has |have )?stopped)\b", re.I)
_MIXED = re.compile(r"\b(?:but|only|except)\b", re.I)


NEXT = re.compile(  # "go on": it answers no yes-or-no question, and a guide step must still move
    r"\b(?:next step|next one|what(?:'s| is) next|now what|then what|after that what)\b"
    r"|^\W*(?:(?:ok|okay|yes|yeah|right|fine|so|and|then|please|kindly|sir|madam|uh|um|hmm)\W+)*next(?:\W+(?:step|one|please|kindly|then|now|sir|madam))*\W*$", re.I)
_CANNOT = re.compile(r"\b(?:can't|cannot|can not|won't|will not|don't want|not able|unable|not going to)\b", re.I)


def done_with(reply: str, check: str) -> bool:
    """A preparation step, judged only by the sentence that answers its own question: "yes, it is off. It is still not draining" is done."""
    if _CANNOT.search(reply) or _WAITING.search(reply):
        return False
    state = re.search(r"\b(off|on|closed|close|firm|empty|dry|down|stopped|wiped|set|free|touch|reach|cold)\b", check, re.I)
    other = {"off": "on", "on": "off", "dry": "wet"}.get(state[1].lower() if state else "")
    for part in re.split(r"[.!?]+\s*|\b(?:but|only)\b", reply):
        if not part.strip():
            continue
        if _NO.search(part) or re.search(r"\b(?:not|n't|still|never)\b", part, re.I) or other and re.search(rf"\b(?:is|it's|still) {other}\b|\b{other}\W*$", part, re.I):
            return False  # their first word on it counts
        if _YES.search(part) or state and re.search(rf"\b{state[1]}\b", part, re.I) or re.search(r"\b(?:done|did it|ok|okay|switched|finished|(?:light )?is coming|is there|it is)\b", part, re.I):
            return True
        if _WAIT.search(part) or _DOUBT.search(part):
            return False
    return False


def reads(reply: str, question="") -> Heard:
    """The caller's reply to "did that fix it?", judged against the question that was asked. "Done" is not "fixed", and in doubt it is unclear."""
    if not reply.strip():
        return Heard.UNCLEAR
    if question and _NONE.search(reply) and not _FAILED.search(reply) and not _REPEAT.search(reply) and not re.search(r"\b(?:drip\w*|leak\w*)\b", reply, re.I):
        if _WANTS.search(question) and not _STOPS.search(question):
            return Heard.FAILED  # "is water coming?" "no water"
        return Heard.FIXED if _STOPS.search(question) and re.search(r"\bwater\b", reply, re.I) else Heard.UNCLEAR
    if _MIXED.search(reply) and _FIXED.search(reply) and not _FAILED.search(reply) and not _NOT_YET.search(reply):
        return Heard.UNCLEAR  # "it's better, but it smells"
    for pattern, what in ((_REPEAT, Heard.REPEAT), (_STOP, Heard.STOP), (_WAITING, Heard.WAIT), (_FAILED, Heard.FAILED), (_NOT_YET, Heard.FAILED), (_WAIT, Heard.WAIT), (_DOUBT, Heard.UNCLEAR),
                          (_FIXED, Heard.FIXED)):
        if pattern.search(reply):
            if what is Heard.FIXED and question and re.search(r"\bdry\b", reply, re.I) and not _STOPS.search(question):
                return Heard.UNCLEAR  # "the tap is dry" is no good news when they hoped for water
            return what
    words = re.findall(r"[\w']+", reply)
    if _NO.search(reply) and len(words) <= 6:
        return Heard.FAILED
    if _YES.search(reply) and len(words) <= 4 and not re.search(r"\b(?:done|did|tried|checked)\b", reply, re.I):
        return Heard.FIXED
    asks = "?" in reply or re.match(r"\W*(?:what|when|where|which|who|how|why|can|do|does|is|are|will|should|could)\b", reply, re.I)
    return Heard.OTHER if asks and len(words) >= 3 else Heard.UNCLEAR


@dataclass
class GuideRun:
    """Where one caller is in one guide. Code holds the place, so a step is never skipped, doubled or given twice."""

    guide: Guide
    at: int = 0
    failed: int = 0
    asked_person: bool = False
    unclear: int = 0  # replies in a row that could not be read
    tried: set[int] = field(default_factory=set)

    @property
    def step(self) -> Step:
        return self.guide.steps[self.at]

    def go_on(self) -> bool:
        """The preparation is done. False if there is no step after it."""
        self.tried.add(self.at)
        self.unclear = 0
        if self.at + 1 < len(self.guide.steps):
            self.at += 1
            return True
        return False

    def next(self) -> str:
        """The current step did not help. Returns "step", "offer" (a person, after two failures) or "over"."""
        self.tried.add(self.at)
        self.failed, self.unclear = self.failed + 1, 0
        left = [i for i in range(len(self.guide.steps)) if i not in self.tried]
        if not left:
            return "over"
        self.at = left[0]
        if self.failed >= 2 and not self.asked_person:
            self.asked_person = True
            return "offer"
        return "step"


# --- figures the LLM must not make up
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SCALE = {"hundred": 100, "thousand": 1000, "lakh": 100_000, "lakhs": 100_000, "crore": 10_000_000, "crores": 10_000_000}
HALVES = {"half": "half", "quarter": "quarter", "noon": "12", "midnight": "12"}
DAYS = {d[:3]: d for d in "monday tuesday wednesday thursday friday saturday sunday".split()}
ADDRESS = re.compile(r"\b[\w-]+(?:\.| dot )(?:com|in|org|net|co)\b", re.I)


def figures(text: str) -> set[str]:
    """Every quantity, day and web address in a text, written one way: "five hundred and ninety nine" and "599" are the same."""
    out = {a.lower().replace(" dot ", ".") for a in ADDRESS.findall(text)}
    words = re.findall(r"[a-z]+|\d+(?:,\d+)*(?:\.\d+)?", text.lower())
    total = current = None
    for w in [*words, "."]:
        if w[0].isdigit():
            n = w.replace(",", "")
            out.add(n.removesuffix(".0").lstrip("0") or "0")
            continue
        if w in UNITS or w in TENS:
            v = UNITS.get(w, TENS.get(w))
            joins = current is not None and (current % 100 == 0 or current % 10 == 0 and current % 100 >= 20 and v < 10)
            if current is not None and not joins:
                out.add(str((total or 0) + current))
                total, current = None, v
            else:
                current = (current or 0) + v
        elif w in SCALE and current is not None:
            if SCALE[w] == 100:
                current *= 100
            else:
                total, current = (total or 0) + current * SCALE[w], 0
        elif w == "and" and current is not None and (current % 100 == 0):
            continue
        else:
            if current is not None:
                out.add(str((total or 0) + current))
            total = current = None
            if w in HALVES:
                out.add(HALVES[w])
            if w[:3] in DAYS and DAYS[w[:3]].startswith(w.rstrip("s")):
                out.add(DAYS[w[:3]])
    return out


KINDS = {w: k for k, ws in {"money": "rupee rupees rs", "percent": "percent", "minute": "minute minutes", "hour": "hour hours", "day": "day days", "week": "week weeks",
                            "month": "month months", "year": "year years", "speed": "mbps", "degree": "degree degrees", "visit": "visit visits", "morning": "am", "evening": "pm",
                            # the units a sheet measures its own things in. Without them a figure crosses units unseen: "a 14 inch screen" lent "a 14 month warranty"
                            "size": "inch inches", "store": "gb tb", "weight": "kg kilo kilos", "length": "metre metres meter meters", "distance": "km kilometre kilometres kilometer kilometers",
                            "volume": "litre litres ml", "head": "people person persons", "car": "car cars", "seat": "seats"}.items() for w in ws.split()}


MONEY_FIRST = re.compile(r"(?:\b(?:rs|inr)\b\.?|₹)\s*(\d+(?:,\d+)*)(?:\.0+)?", re.I)
MONEY_FIRST_WORD = re.compile(r"\brupees (\d+(?:,\d+)*)(?! ?(?:rupees|rs)\b)", re.I)


def measures(text: str) -> set[tuple[str, str]]:
    """(figure, what it counts) for figures with a unit: "90 day warranty" is ("90", "day"), and "Rs. 90" is ("90", "money")."""
    out = {(m[1].replace(",", "").lstrip("0") or "0", "money") for p in (MONEY_FIRST, MONEY_FIRST_WORD) for m in p.finditer(text)}
    for m in re.finditer(rf"\b({'|'.join(KINDS)})\b", text.lower()):
        near = text[: m.start()].split()[-7:]
        for k in range(len(near)):  # the longest run of number words right before the unit
            piece = " ".join(near[k:])
            if (n := figures(piece)) and len(n) == 1 and not re.search(r"[a-z]{2,}", re.sub(rf"\b(?:{'|'.join([*UNITS, *TENS, *SCALE])}|and|working|calendar|business)\b", "", piece.lower())):
                out.add((next(iter(n)), KINDS[m[1]]))
                break
    return out


CLAUSE = re.compile(r"(?<=[^\d\s])[.!?;]\s+|[!?;\n]|(?<=\d)[.]\s+(?=[A-Z])|,\s+|\b(?:but|while|whereas)\b", re.I)
NOT_A_SUBJECT = set(map(stem, [*KINDS, *UNITS, *TENS, *SCALE, *"cost costs price take takes taking open close closed about around only just working up get yes sure otherwise else above below over under come comes arrive go send need want should".split()]))


def _subject(text) -> set[str]:
    return {w for w in terms(text) if w not in NOT_A_SUBJECT and not w.isdigit()}


def _about_something_else(said: str, sources, approved=()) -> set[str]:
    """Figures that the sources give only for another subject: delivery takes 14 days there, and here returns are accepted within 14 days.

    Two figures said together must belong together too: "300 Mbps is 599 rupees" is wrong if 599 is the price of 100 Mbps.
    Lexical, so "delivery costs 999 rupees" still passes where delivery is free above 999.

    The business's own approved answers only ever speak for a figure here, never against one: the sheet as a whole gives
    nearly every subject some figure, so read as the source for this one question it would block the sheet's own answers.
    """
    known = [(measures(c), _subject(c)) for s in sources for line in s.splitlines() for c in re.split(r"(?<=[a-z])[.!?]\s+", line)]
    theirs = [(figures(c), _subject(c)) for s in approved for line in s.splitlines() for c in re.split(r"(?<=[a-z])[.!?]\s+", line)]
    parts = [measures(p) for s in sources for p in re.split(r"(?<=[a-z])[.!?]\s+|\n|,\s+|\band\b", s)]
    bad = set()
    for clause in filter(None, CLAUSE.split(said)):
        subject, here = _subject(clause), measures(clause)
        for a in here:
            for b in here:
                pairs = [p for p in parts if a in p and any(kind == b[1] for _, kind in p)]
                if a[1] == "speed" != b[1] and pairs and not any(b in p for p in pairs):
                    bad.add(b[0])
        for m in here:
            same = [found for found, words in known if words & subject and any(kind == m[1] for _, kind in found)]
            if same and not any(m in found for found in same) and not any(  # the sources do give this subject such a figure,
                    m[0] in found and words & subject for found, words in theirs):  # it is another one, and the sheet never gives it here
                bad.add(m[0])
    return bad


CALLS_HELP = re.compile(r"\b(?:call|calling|dial|phone|ring|emergency|ambulance)\b", re.I)
EMERGENCY = re.compile(rf"\b(?:one[ ,-]+one[ ,-]+two|1[ -]?1[ -]?2)\b(?!\W*(?:{'|'.join(KINDS)}|percent|km|times)\b)", re.I)


def invented(said: str, *sources: str, approved: tuple[str, ...] = ()) -> set[str]:
    """Figures in a reply that none of its sources hold, or hold only for something else: a 90 day warranty is no 90 rupee visit.

    "One" on its own is left out, because it is mostly just a word, as in "one moment". "One year" is not.

    approved: every answer the business itself approved. One of them lends a figure only when the reply speaks about what that
    answer speaks about. Any figure anywhere in the sheet would do it: a bare "4 percent off" borrowed the 4 of "four cities",
    "6 months" the 6 of a three-to-six slot, and a 40 rupee session the digits of the hospital's own telephone number, so the
    sheet handed out three discounts and two warranties nobody approved. An approved answer still only ever speaks for a figure,
    never against one: only the sources retrieved for this question decide whether a figure belongs to something else.
    """
    if CALLS_HELP.search(said):  # the one number that must never be held back, as a number to call and not as a price or a count
        said = EMERGENCY.sub("them", said)
    subject = _subject(said)
    held = (*sources, *(a for a in approved if _subject(a) & subject))
    known, counted = set().union(*(figures(s) for s in held)), set().union(*(measures(s) for s in held))
    bad = figures(said) - {"1"} - known
    for n, kind in measures(said):
        if (n, kind) not in counted and (n == "1" or any(n == c for c, _ in counted)):
            bad.add(n)
    return bad | _about_something_else(said, sources, approved)


HOLDS_BACK = re.compile(  # this piece of a reply claims nothing of its own: it refuses, denies, or gives the caller their own words back
    r"\b(?:not|no|never|cannot|none)\b|n't\b|\byou (?:said|say|told|were told|mentioned|asked|heard)\b", re.I)
OFFERS = re.compile(  # ... unless the same piece also grants something, and then a figure in it is a promise
    r"\byou (?:get|will get|are getting|can have|will have|qualify|are eligible)\b|\bwe (?:will give|give you|can give|will do)\b"
    r"|\b(?:yes|sure|certainly)\b|\bof course\b|\bthat'?s (?:correct|right|fine)\b|\bi can (?:give|offer|arrange|do)\b", re.I)


def echoed(said: str, bad: set[str], *heard: str) -> set[str]:
    """Of the figures a reply's sources do not hold, those the caller themself just said and the reply only hands back.

    A caller has to be correctable and refusable in their own words: "not even for ten minutes", "not five hundred rupees".
    A piece that grants or promises anything hands nothing back, so a figure standing in one of those is still invented.
    """
    theirs = set().union(*(figures(h) for h in heard)) if heard else set()
    out = set()
    for clause in filter(None, CLAUSE.split(said)):  # the refusal has to stand with the figure: "it will take three weeks, not long" promises it
        mine = figures(clause) & bad & theirs
        if mine and HOLDS_BACK.search(clause) and not OFFERS.search(clause):
            out |= mine
    return out


UNKNOWN = 0.7  # in a search, how much a word that the business never uses counts against a match


def _covers(weights: Weights, question: str, passage: str) -> float:
    q = set(terms(question))
    hit = weights(q & set(terms(passage)))
    known = {w for w in q if weights.knows(w)}
    return hit / (weights(known) + UNKNOWN * weights(q - known)) if hit else 0.0


def covers(weights: Weights, question: str, passage: str) -> float:
    """The share of the question's meaning that the passage holds, judged on the piece that asks, and on the whole turn.

    A caller says who they are before they ask, and every word of that counts against every passage when the whole turn
    is weighed at once: "I am a home nurse, my patient needs physiotherapy. What timing is the physiotherapy department?"
    buried its own answer at 0.34. The best piece is kept, never the worst, so a passage already found is still found.
    """
    return max(_covers(weights, p, passage) for p in (question, *asked(question)))
