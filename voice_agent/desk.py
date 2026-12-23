"""Decides, in code, what each caller turn needs: a fixed line, a repair step, a lookup, a write, or the LLM (decision 51).

One Desk per call. The business and call IDs come from the server, and who is verified is known only here. Nothing in this file is shown to the LLM.
"""

import asyncio
import hmac
import json
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum, auto

from voice_agent.knowledge import FOUND, Approved, Guide, GuideRun, Heard, Weights, covers, invented, reads, terms
from voice_agent.numbers import SAY, Kind, answer
from voice_agent.store import Passage, Store, Unavailable

INDIA = timezone(timedelta(hours=5, minutes=30))
LIMIT_S = 1.0  # longest a caller waits for the database
WAIT_S = 0.3  # after this, "Let me check that for you"
CALL_TRIES, ORDER_TRIES, BUSINESS_TRIES = 3, 6, 100  # failed identity checks: in a call; for one order and in the whole business over a day
CALLBACK_LEAD_H, WINDOW_H = 1, 3

# "Fire" is also how the engine mishears "five", so on its own it proves nothing.
HAZARD = re.compile(
    r"\b(?:smok(?:e|ing)|spark(?:s|ing)?|flames?|burn(?:ing|ed|t) (?:smell|wire|plug|socket)|(?:wire|plug|socket|switch|machine|cable|motor|battery|board|fridge|router|ac|it) (?:is |has )?(?:\w+ )?(?:burning|burnt|on fire|caught fire|melting)"
    r"|smell(?:s|ing)? (?:of |like )?(?:\w+ )?burning|(?:something|everything|house|home|kitchen|room|building|door|curtain|cloth|clothes)(?: is|'s| are)? (?:\w+ )?burning|on fire|caught fire|catch(?:ing)? fire"
    r"|(?:there is|there's|big|small|a) (?:a )?fire(?! (?:tv|stick|safety|proof|drill|exit|alarm|extinguisher|insurance|two|one|three|four|five|six|seven|eight|nine|zero))|fire (?:in|at|near|inside|from|has|broke|please|help)"
    r"|gas (?:is )?(?:\w+ )?leak(?:ing|age|s)?|leak(?:ing|age)? (?:of )?gas|smell(?:s|ing)? (?:of |like )?(?:the )?gas|gas(?: \w+)? smell|cylinder (?:is |has |was )?(?:\w+ )?leak\w*|leak\w* (?:in |from )?(?:the |my |our )?(?:gas |lpg )?cylinder"
    r"|electric(?:al)? shock|electrocut\w+|shock (?:from|of current)|(?:got|get|getting|gave|gives|giving) (?:me |him |her |us )?(?:a |an )?shocks?(?= (?:from|when (?:i|he|she|we) touch\w*)|\W*$)"
    r"|(?:getting|got|get|gets|am|was|is|been|be) (?:\w+ )?shocked (?:by|from|when|while|touching)(?! (?:\w+ ){0,2}(?:price|bill|cost|charge|charges|amount|service|quality|behaviou?r|news|response))"
    r"|short circuit\w*|(?:there is|there's|has|have|having|giving|gives|passing) (?:some |electric )?current(?= (?:in|on|from|and|when|through)|\W*$)|current (?:is )?(?:passing|leaking|leakage)"
    r"|(?:getting|got|feel|feeling) (?:the )?current (?:from|in|when)|explo(?:ded|sion|ding)|blast(?:ed)?|unconscious|not breathing|can't breathe|cannot breathe|bleeding|heart attack|faint(?:ed|ing)|passed out|(?<!table )(?<!chair )(?<!shelf )(?<!sofa )(?<!cot )(?<!bed )(?<!rack )(?<!stand )(?<!has )(?<!just )collapsed|collapsed on|(?<!table )(?<!chair )(?<!shelf )(?<!sofa )(?<!cot )(?<!bed )(?<!rack )(?<!stand )(?:has |just |has just )collapsed"
    r"|(?:kill|hurt|harm)(?:ing)? myself|suicide|(?:end|ending|take|taking) my (?:own )?life|(?:want|going) to die|(?:don't|do not|dont) (?:want to|wanna) (?:live(?! (?:in|with|at|here|there|near|on))|be alive)|no reason to live|(?:i'll|i will|want to|going to|gonna) jump (?:from|off|out of|in front))\b", re.I)
HARMLESS = re.compile(r"\b(?:smoke|fire) (?:detector|alarm|extinguisher|tv|stick)|\bspark plug|\bburning question", re.I)
NEGATES = re.compile(r"\b(?:no|not|without|never|isn't|wasn't|don't see|not any)(?: (?:any|a|the|see|like|more|sign of|signs of))*\W*$", re.I)


def danger(said: str) -> bool:
    """Someone may be in danger. Only a "no" right before the hazard itself takes it back: "no power and smoke is coming" is a danger."""
    return any(not HARMLESS.match(said[m.start() :]) and not NEGATES.search(said[: m.start()]) for m in HAZARD.finditer(said))


PERSON = re.compile(
    r"\b(?:(?:speak|talk|connect|transfer|put|pass|get)(?: \w+){0,3} (?:to|with|through|me)?(?: \w+){0,3}\s*(?:person|human|agent|someone|somebody|operator|representative|executive|manager|supervisor|staff|customer care)"
    r"|(?:real|actual|human) (?:person|being|agent)|(?:want|need) (?:a |an |the )?(?:person|human|agent|operator|manager|supervisor|executive))\b", re.I)
IS_HUMAN = re.compile(r"\bare (?:you|u) (?:\w+ )?(?:a |an )?(?:real|human|person|robot|bot|computer|machine|ai)\b", re.I)
UPSET = re.compile(
    r"\b(?:useless|pathetic|ridiculous|terrible|horrible|worst|fed up|sick of|tired of|frustrat\w+|angry|cheat(?:ed|ing|ers?)|fraud|nonsense|waste of|nobody (?:is )?(?:help|listen|answer|pick)\w*"
    r"|(?:third|fourth|fifth|tenth|many|several|so many|hundred) times?)\b", re.I)
PAYMENT = re.compile(
    r"\b(?:charged (?:me )?(?:twice|double|extra|wrong\w*)|(?:money|amount|payment)(?: \w+){0,3} (?:deducted|debited|failed|stuck|gone|not (?:received|credited|refunded))"
    r"|(?:deducted|debited)|paid (?:twice|two times)|double (?:payment|charge)|refund (?:not|hasn't|has not|still)|(?:where|when)(?:'s| is| will)?(?: \w+){0,3} (?:my )?refund)\b", re.I)
LEGAL = re.compile(r"\b(?:consumer (?:court|forum)|court|lawyer|advocate|legal (?:action|notice)|sue|police(?: complaint)?)\b", re.I)
TICKET = re.compile(
    r"\b(?:(?:raise|register|file|log|lodge|make|create|open|put)(?: \w+){0,3} (?:complaint|ticket|request)|(?:technician|engineer|mechanic|repair|visit)(?: \w+){0,2} (?:scheduled|booked|arranged|sent)|(?:book|scheduled?|arrange|send|need|want)(?: \w+){0,3} (?:technician|repair|engineer|mechanic|service visit|visit))\b", re.I)
HINT = re.compile(r"\b(?:technician|engineer|mechanic|visit|ticket|someone|a person|arrange\w*|schedul\w*)\b", re.I)  # the LLM spoke of something only a person can do
TAKES_UP = re.compile(r"\b(?:send|arrange|book|schedule|raise|do (?:it|that|so)|go ahead)\b", re.I)
CALLBACK = re.compile(r"\b(?:call ?back|call me (?:back|later|tomorrow)|(?:ask|tell|have|get) (?:someone|somebody|them|a person) (?:to )?call)\b", re.I)
STATUS = re.compile(
    r"\b(?:(?:where|when|status|track\w*|update)\b(?: \w+'?\w*){0,6} (?:order|parcel|package|delivery|shipment)|(?:order|parcel|package|delivery|shipment)(?: \w+'?\w*){0,5} (?:status|come|coming|arrive|arriving|reach|reached|delivered|shipped|late|delayed|track\w*)"
    r"|(?:check|find) (?:on )?(?:my|the) (?:order|parcel|package|delivery|shipment))\b", re.I)
MINE = re.compile(r"\b(?:my|the|our|this) (?:\w+ )?(?:order|parcel|package|delivery|shipment)\b|\border (?:number|id|no)\b|\btrack\w*\b", re.I)
BYE = re.compile(r"^\W*(?:(?:ok|okay|no|alright|all right|thanks?|thank you|thank you so much|great|good|fine|sir|madam|that's all|that is all|that's it|nothing else|very much)\W+)*(?:good ?bye|bye(?: bye)?|that's all|that is all|nothing else|have a (?:good|nice) day)(?:\W+(?:thanks?|thank you|bye|sir|madam|for now))*\W*$", re.I)
CHAT = re.compile(r"^\W*(?:hello|hi|hey|namaste|good (?:morning|afternoon|evening)|thanks?|thank you|okay|ok|who (?:are|is) (?:you|this)|how are you|can you hear me|what can you do|help me|i need help)\b", re.I)
# "What do you do?", "what do you sell", "what can you do", "what's up": answered with the business's own description.
ABOUT = re.compile(
    r"^\W*(?:(?:yo|hey|hi|hello|huh|ok|okay|so|and|well|um|uh|please|tell me|can you tell me|i want to know|sorry|no|sir|madam)\W+)*"
    r"(?:what(?:'s| is| all| else| exactly| kind of (?:things|work|products|services|stuff)| things| products| services| work| type of (?:products|services|work))*"
    r" (?:do|can|does|are|will) (?:you|u|this company|your company|the company|this shop|your shop|this store|your store|this business|it|they) ?(?:guys|people|all|really|actually|even|exactly|deal|help|do|sell|offer|provide|repair|have|make|doing|selling)*"
    r"(?: (?:do|sell|offer|provide|help|with|in|me|for|exactly|here|it|about|there))*"
    r"|(?:how|who) (?:can|do|are) you(?: guys)?(?: (?:help|assist|do))?(?: me)?|what(?:'s| is) up|what(?:'s| is) this(?: (?:company|business|shop|store|number|about))?"
    r"|what(?:'s| is) your (?:business|company|work|shop|store|service|services)|(?:about|tell me about) (?:yourself|your (?:business|company|shop|store|services|products)|you)"
    r"|(?:i need|need|can you) (?:some )?help(?: me)?|help(?: me)?)\W*(?:(?:sir|madam|please|then|now|exactly|bro|man)\W*)*$", re.I)
THANKS = re.compile(r"^\W*(?:(?:ok|okay|no|great|good|oh)\W+)*(?:thanks?|thank you)\b(?!.*\b(?:but|please|yes)\b)", re.I)
WHO = re.compile(r"\b(?:your (?:good |full )?name|who (?:is|are) (?:this|you|speaking|there)|(?:whom|who) am i (?:speaking|talking)|what should i call you)\b", re.I)
LANGUAGE = re.compile(
    r"\b(?:(?:speak|talk|say|know|understand|in|have|support)(?: \w+){0,3} (?:hindi|tamil|telugu|kannada|malayalam|marathi|bengali|bangla|gujarati|punjabi|urdu|odia)"
    r"|(?:hindi|tamil|telugu|kannada|malayalam|marathi|bengali|bangla|gujarati|punjabi|urdu|odia) (?:mein|me|mai|please|bolo|bol|baat|lo|il|alli|speak|language))\b", re.I)
LISTENING = re.compile(
    r"\b(?:(?:small|one|a|some|quick) (?:small |quick |little )?(?:doubt|question|query|enquiry|inquiry)|(?:going|wanted|want|have|need) to (?:ask|enquire|know) (?:you )?something"
    r"|just (?:checking|testing)|checking (?:whether|if) (?:this|the) (?:number|line))\b", re.I)
# A question that wants a fact. Only these may end in "I don't know": everything else is talk, and the LLM can answer talk.
ASKS = re.compile(
    r"\?|^\W*(?:(?:and|so|but|ok|okay|sir|madam|please|hello|hi|leave (?:that|it)|tell me|can you tell me)\W+)*(?:what|when|where|which|who|whose|how|why|is|are|do|does|did|can|could|will|would|should|have|has|may)\b"
    r"|\b(?:till (?:what|when|how)|how (?:much|many|long)|what time)\b", re.I)
TALK = re.compile(r"\b(?:not (?:getting|understanding|following) you|(?:didn't|did not|don't|do not|can't) (?:understand|get|follow) (?:you|that|what|it)?|tell (?:me )?properly|explain|what do you mean|how are you|are you there|so hot|weather)\b", re.I)
TOPICS = (("payment", r"pay|paid|bill|money|refund|charge|debit|deduct"), ("return", r"return|exchange|replace"), ("connection", r"internet|connection|router|wifi|network"),
          ("repair", r"repair|technician|engineer|mechanic|not (?:working|cooling|starting|draining)|leak|broken|visit"), ("order", r"order|parcel|package|delivery|shipment"))
_DONE = r"(?:transferred|connected|booked|scheduled|arranged|escalated|created|raised|registered|forwarded|checked|looked|noted|logged|cancelled|refunded|processed|submitted|informed|saved|updated|filed|placed|sent|put|made|opened|confirmed|approved)"
_DOING = r"(?:transferring|connecting|booking|scheduling|arranging|escalating|creating|raising|registering|forwarding|checking|looking|noting|cancelling|refunding|processing|submitting|informing|updating|filing|sending|opening)"
_THING = r"(?:ticket|request|complaint|call ?back|appointment|visit|refund|order|account|technician|details|number|you|it|that|this|issue|team|booking|payment)"
CLAIM = (
    re.compile(rf"\b(?:i|we)(?: have|'ve| had| am|'m| are|'re)?(?: \w+ly| just| already| now| also)* (?:{_DONE}|{_DOING})(?: \w+){{0,5}} {_THING}\b", re.I),
    re.compile(r"\b(?:i|we)(?:'ll| will|'m going to| am going to|'re going to| are going to| can)(?: \w+ly| just| now| also)* "
               r"(?:transfer|connect|book|schedule|arrange|escalate|create|raise|register|forward|check (?:it|that|this|your|on)|look (?:it|that|this|into)|note (?:it|that|this|down|your)|send|call|pass|inform|cancel|refund|file)\b", re.I),
    re.compile(rf"\b{_THING}(?: is|'s| has| have| was)(?: (?:now|already|just|successfully|also))*(?: been| being)?(?: (?:now|already|just|successfully))* (?:{_DONE}|on its way)\b", re.I),
    re.compile(r"\b(?:someone|somebody|they|(?:a|the|our|one of our) (?:\w+ )?(?:person|technician|colleague|team|staff|agent|executive|engineer|manager)|we|i)(?: will|'ll| is going to| are going to)(?: \w+ly)? "
               r"(?:call|contact|phone|reach|get back to|ring|visit|come|follow up)\b", re.I),
    re.compile(r"\b(?:someone|somebody|(?:a|the|our|your|one of our) (?:\w+ )?(?:person|technician|colleague|team|staff|agent|executive|engineer|manager|refund|order|parcel|package|delivery|replacement|money))"
               r"(?: is|'s| are) (?:\w+ly |already |now )?(?:coming|on (?:the|its|his|her|their) way|out for delivery|arriving|reaching)\b", re.I),
    re.compile(r"\b(?:i|we)(?: have|'ve| had| am|'m| are|'re| will|'ll)?(?: \w+ly| just| already| now)* (?:send|sending|sent|dispatch(?:ed|ing)?) (?:someone|somebody|(?:a|the|our) \w+)\b", re.I),
    re.compile(r"\b(?:i|we)(?: have|'ve| had| am|'m| are|'re)(?: \w+ly| just| already| now)* (?:pass(?:ed|ing)|shar(?:ed|ing)|(?:told|telling)(?! you)|alert(?:ed|ing)|notif(?:ied|ying)|waiv(?:ed|ing)|reduc(?:ed|ing)|fix(?:ed|ing))\b", re.I),
    re.compile(r"\b(?:i|we)(?: will|'ll| can)(?: \w+ly| just| now)* (?:give|offer|get) (?:you|your|him|her)\b(?! (?:information|details|an idea|some (?:information|details)))|\b(?:i|we)(?: will|'ll| can)(?: \w+ly| just)* (?:waive|reduce)\b", re.I),
    re.compile(r"\byou(?: will|'ll| should| are going to)(?: \w+ly)? (?:get|receive|hear)(?: \w+){0,2} (?:call|callback|visit|confirmation|message|update|email|sms)\b", re.I),
    re.compile(r"\byou(?: will|'ll| are going to)(?: \w+ly)? (?:get|receive|have)(?: \w+){0,2} refund\b(?! (?:within|in|after|if|once|only|to|when))", re.I))
SOFT = re.compile(r"\b(?:i|we)(?:'ve| have)? (?:heard|understand|understood|noticed) (?:you|that|your|it|this)?\b", re.I)
AGREES = {*"""yes yeah yep ya haan ha ok okay sure please go ahead do it do that raise register file make create save book send note the a an my this it that one complaint ticket
request callback call back me technician visit then now sir madam thanks thank you""".split()}  # beside a yes, these still mean yes
NOT_YET = {*"ok okay right please thanks thank you sir madam then now".split()}
ORDINAL = "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split()
HOUR = "twelve one two three four five six seven eight nine ten eleven".split()


def claims_action(said: str) -> bool:
    """The LLM says that it did or will do something. It has no tools, so this is never true."""
    said = SOFT.sub(" ", said.replace("’", "'"))
    for m in (m for p in CLAIM for m in p.finditer(said)):
        if not re.search(r"\b(?:can't|cannot|can not|not|never|unable|if|unless|until|once|when|n't)\b(?:(?!\b(?:so|but|and)\b)[^,.;])*$", said[: m.end()][max(0, m.start() - 40) :], re.I):
            return True
    return False


def find_passages(weights: Weights, question: str, rows: list[Passage], facts: list[str]) -> tuple[list[Passage], bool]:
    """The best two passages that hold enough of the question, and whether the business's fixed facts do."""
    scored = sorted(((covers(weights, question, f"{r.section} {r.text}"), i, r) for i, r in enumerate(rows)), key=lambda x: (-x[0], x[1]))
    return [r for c, _, r in scored if c >= FOUND][:2], max((covers(weights, question, f) for f in facts), default=0) >= FOUND


def spoken_day(day: date) -> str:
    n = day.day
    nth = ORDINAL[n - 1] if n <= 20 else {30: "thirtieth", 31: "thirty first"}.get(n) or f"twenty {ORDINAL[n - 21]}"
    return f"{day:%A} the {nth} of {day:%B}"


def windows(at: datetime, hours: tuple[int, int], closed: tuple[str, ...]) -> list[tuple[datetime, datetime, str]]:
    """The next two callback times inside the business's hours, India time."""
    out, first = [], at.astimezone(INDIA)
    for d in range(14):
        day = (first + timedelta(days=d)).date()
        if day.strftime("%A").lower() in closed:
            continue
        for h in range(hours[0], hours[1] - WINDOW_H + 1, WINDOW_H):
            start = datetime(day.year, day.month, day.day, h, tzinfo=INDIA)
            if start < first + timedelta(hours=CALLBACK_LEAD_H):
                continue
            name = {0: "today", 1: "tomorrow"}.get(d, f"on {day:%A}")
            part = "in the morning" if h + WINDOW_H <= 12 else "in the evening" if h >= 17 else "in the afternoon" if h >= 12 else ""
            out.append((start, start + timedelta(hours=WINDOW_H), f"{name} between {HOUR[h % 12]} and {HOUR[(h + WINDOW_H) % 12]} {part}".strip()))
            if len(out) == 2:
                return out
    return out


class Do(Enum):
    LINE = auto()  # a fixed line, with fields
    TEXT = auto()  # the business's own approved words
    LLM = auto()


@dataclass(frozen=True)
class Act:
    do: Do
    name: str = ""  # the line, or an ID for the text's cached audio
    fields: dict = field(default_factory=dict)
    text: str = ""
    passages: tuple[str, ...] = ()
    hang_up: bool = False
    wants: Kind | None = None  # the next turn should hold this kind of number


def line(name, wants=None, hang_up=False, **fields) -> Act:
    return Act(Do.LINE, name, fields, wants=wants, hang_up=hang_up)


class Need(Enum):
    ORDER = auto()
    PHONE = auto()
    CALLBACK_PHONE = auto()
    PERSON = auto()  # yes or no to a callback
    TICKET = auto()
    WINDOW = auto()
    CALLBACK = auto()
    AGAIN = auto()  # a write failed: try once more?
    STEP = auto()
    TWO_FAILED = auto()


WRITES = (Need.TICKET, Need.CALLBACK, Need.AGAIN)  # a yes to these saves something

class Desk:
    def __init__(self, call_id: str, store: Store, approved: Approved, facts: str, lines: dict, topics: dict, statuses: dict,
                 hours=(10, 19), closed=(), about="", clock=time.time, waiting=None):
        """waiting(): called once when a lookup takes long enough that the caller should hear something."""
        self._id, self._store, self._approved, self._facts, self._lines = call_id, store, approved, facts, lines
        self._topics, self._statuses, self._hours, self._closed, self._clock, self._waiting = topics, statuses, hours, closed, clock, waiting
        self.need: Need | None = None
        self.guide: GuideRun | None = None
        self._order = self._phone = ""  # confirmed by the caller in this call; proves nothing yet
        self._verified: set[str] = set()
        self._failed, self._writes, self._pending, self._unclear = 0, 0, None, False
        self._told_about, self._hinted, self._before = False, False, ""  # _hinted: the LLM has just spoken of a technician, a visit, a person
        self._about, self._lost = about, 0  # _lost: how many questions in a row had no answer
        self._unsure_write = None
        self._windows, self._window, self._words, self._topic = [], None, "", "other"
        self._weights: Weights | None = None
        self.passages: tuple[str, ...] = ()
        self._sources: list[str] = [facts]
        self.calls: list[dict] = []  # tool calls, for the turn record

    # --- the database, off the audio loop
    async def _tool(self, name, given, work, *args):
        """Runs one tool with a time limit. Raises Unavailable, never returns a guess."""
        began, result = time.monotonic(), "ok"
        task = asyncio.create_task(asyncio.to_thread(work, *args))
        try:
            done, _ = await asyncio.wait({task}, timeout=WAIT_S)
            if not done:
                if self._waiting:
                    await self._waiting()
                done, _ = await asyncio.wait({task}, timeout=LIMIT_S - WAIT_S)
            if not done:
                task.add_done_callback(lambda t: t.cancelled() or t.exception())
                raise Unavailable("too slow")
            return task.result()
        except Unavailable:
            result = "unavailable"
            raise
        finally:
            ms = round((time.monotonic() - began) * 1000, 1)
            self.calls.append({"tool": name, "result": result, "ms": ms})
            log = asyncio.create_task(asyncio.to_thread(self._log, name, json.dumps(given), result, ms))
            log.add_done_callback(lambda t: t.cancelled() or t.exception())

    def _log(self, *row):
        try:
            self._store.add_tool_call(self._id, *row)
        except Unavailable:
            pass  # the turn record holds it too

    # --- one caller turn
    async def turn(self, said: str, damaged=False) -> Act:
        """damaged: some of what they said was lost. said: the caller's redacted words, without an order or phone number (those are confirmed first, then given to numbers())."""
        self._sources.append(said)
        hinted, self._hinted = self._hinted, False
        before, self._before = self._before, said
        if danger(said):
            self._drop()
            return line("danger")
        if hinted and not self.need and len(said.split()) <= 8 and answer(said) is not False and (answer(said) or TAKES_UP.search(said)):
            return self._ask_ticket(f"{before} {said}".strip())  # "yes, please send": to what the LLM has just said a person can do
        if self.need and (act := await self._expected(said, damaged)):
            return act
        return await self._fresh(said)

    def _drop(self):
        self.need, self.guide, self._pending, self._unclear = None, None, None, False

    def again(self) -> Act | None:
        """The question that is waiting for an answer, to be asked once more."""
        return self._ask_again(self.need) if self.need and self.need is not Need.STEP else None

    def gave_up(self):
        """A number could not be captured. The caller has just been told that a person can help."""
        self._drop()

    async def _fresh(self, said) -> Act:
        if BYE.match(said) and not self.guide:
            return line("goodbye", hang_up=True)
        if self._about and ABOUT.match(said):
            self._lost, self._told_about = 0, True
            return self._resume(Act(Do.TEXT, "about", text=self._about))
        for pattern, name in ((LANGUAGE, "english_only"), (WHO, "who_am_i")):
            if name in self._lines and pattern.search(said):
                return self._resume(line(name))
        if IS_HUMAN.search(said):
            return Act(Do.LLM)
        if CALLBACK.search(said):
            return self._ask_callback(said)
        if PERSON.search(said) or LEGAL.search(said) or PAYMENT.search(said):
            return self._offer_person(said)
        if STATUS.search(said) and MINE.search(said):
            return await self._status()
        if TICKET.search(said):
            return self._ask_ticket(said)
        if UPSET.search(said):
            return self._offer_person(said)
        if (m := LISTENING.search(said)) and len(said[m.end() :].split()) >= 3 and ASKS.search(said[m.end() :]):
            said = said[m.end() :].strip(" ,.")  # "I have one question, what are your timings": the question is what counts
        if found := self._approved.answer(said):
            return self._resume(Act(Do.TEXT, f"answer:{found.id}", text=found.say))
        if not self.guide and (guide := self._approved.guide(said)):
            return self._start(guide)
        return await self._search(said)

    # --- knowledge
    async def _search(self, said) -> Act:
        words = terms(said)
        self.passages = ()
        if not words or CHAT.match(said) and len(words) <= 2:
            return Act(Do.LLM)
        try:
            rows = await self._tool("search_knowledge_base", {"words": words}, self._store.candidates, words)
            if self._weights is None:
                texts = await self._tool("search_knowledge_base", {}, self._store.all_text)
                self._weights = Weights([*texts, *self._facts.splitlines()])
        except Unavailable:
            rows, self._weights = [], self._weights or Weights(self._facts.splitlines())
        good, in_facts = find_passages(self._weights, said, rows, self._facts.splitlines())
        self.passages = tuple(f"{r.section}: {r.text}" if r.section else r.text for r in good)
        if not self.passages and not in_facts and "listening" in self._lines and LISTENING.search(said) and len(said.split()) <= 14:
            return self._resume(line("listening"))  # they have not asked yet
        if not self.passages and not in_facts and (TALK.search(said) or not ASKS.search(said)):
            return Act(Do.LLM)
        if not self.passages and not in_facts:
            self._lost += 1
            if self._told_about and self._lost % 2 == 0:
                return self._offer_person(said)
            if self._about and self._lost % 2 == 0:  # twice in a row: say what can be asked, instead of the same sentence again
                self._told_about = True
                return self._resume(Act(Do.TEXT, "about", text=self._about))
            return self._resume(line("not_known"))
        self._lost = 0
        return Act(Do.LLM, passages=self.passages)

    def check(self, said: str) -> str | None:
        """Before a piece of an LLM reply is spoken: the line to say instead, if it holds a made-up figure or a false claim."""
        if claims_action(said):
            return "nothing_done"
        self._hinted = self._hinted or HINT.search(said) is not None
        # What the caller claimed is no source: "my friend said I get 50 percent off". It may only be repeated as theirs.
        theirs = self._sources[-12:] if re.search(r"\byou (?:said|say|told|mentioned|asked)\b", said, re.I) else ()
        return "not_known" if invented(said, *self.passages, *theirs, self._facts) else None

    # --- guides
    def _start(self, guide: Guide) -> Act:
        self.guide, self.need, self._unclear = GuideRun(guide), Need.STEP, False
        return self._step()

    def _step(self) -> Act:
        self.need = Need.STEP
        return Act(Do.TEXT, f"step:{self.guide.guide.id}:{self.guide.at}", text=f"{self.guide.step.say} {self.guide.step.check}")

    def _resume(self, act: Act) -> Act:
        """A question in the middle of a guide was answered; the guide waits at the same step."""
        if self.guide:
            self.need = Need.STEP
        return act

    async def _guide_says(self, said) -> Act | None:
        run, what = self.guide, reads(said)
        if PERSON.search(said) or LEGAL.search(said):
            return None
        if what is Heard.FIXED:
            self._drop()
            return line("guide_fixed")
        if what is Heard.STOP:
            self._drop()
            return self._offer_person(said)
        if what is Heard.REPEAT:
            return self._step()
        if what is Heard.WAIT:
            return line("guide_waiting")
        if what is Heard.FAILED:
            then = run.next()
            if then == "over":
                self._drop()
                self._words, self.need = f"{run.guide.id}: every step failed", Need.PERSON
                return line("guide_last_failed") if "person_offer" not in self._lines else line("person_offer")
            if then == "offer":
                self.need = Need.TWO_FAILED
                return line("guide_two_failed")
            return self._step()
        if what is Heard.OTHER:
            return None
        if self._approved.answer(said):
            return None
        if run.unclear:
            run.unclear = False
            return self._step()
        run.unclear = True
        return line("guide_unclear")

    # --- replies to what code just asked
    async def _expected(self, said, damaged=False) -> Act | None:
        need = self.need
        if need is Need.STEP:
            return await self._guide_says(said)
        yes = answer(said)
        words = re.findall(r"[a-z']+", said.lower())
        if need in WRITES and set(words) <= NOT_YET:
            yes = None  # "okay", "right", "ok thank you": said while listening, too. Nothing is saved for that
        if yes is None and words and "?" not in said and words[0] in ("yes", "yeah", "yep", "ya", "haan", "ok", "okay", "sure", "please", "go") and set(words) <= AGREES \
                and not (need in WRITES and set(words) <= NOT_YET):
            yes = True  # "yes please raise the complaint"
        if yes is False and len(words) > 5 and words[0] not in ("no", "nope", "nah", "nahi", "nahin", "don't", "not", "wrong"):
            yes = None  # "my washing machine is not draining" holds a "not", but answers nothing
        if THANKS.match(said) and need in (Need.PERSON, Need.TWO_FAILED):
            self._drop()  # "thank you, that solved it": they no longer need what was offered
            return line("guide_fixed") if re.search(r"\b(?:solved|fixed|works|working|sorted)\b", said, re.I) else None
        if yes and damaged:
            yes = None  # part of the reply was lost, and it may have been a "no"
        if need is Need.TWO_FAILED:
            if PERSON.search(said) or re.search(r"\b(?:person|someone|somebody|human)\b", said, re.I):
                self._drop()
                return self._ask_callback(said)
            if yes or re.search(r"\b(?:another|next|try|continue|step|carry on)\b", said, re.I) and yes is not False:
                return self._step()
            if yes is False:
                self._drop()
                return line("write_cancelled")
        elif need is Need.PERSON:
            if yes:
                return self._ask_callback(said, keep=True)
            if yes is False:
                self._drop()
                return line("write_cancelled")
        elif need in (Need.TICKET, Need.CALLBACK, Need.AGAIN):
            if yes:
                return await self._write()
            if yes is False:
                self._drop()
                return line("write_cancelled")
        elif need is Need.WINDOW:
            pick = self._picked(said)
            if pick is not None:
                self._window, self.need, self._unclear = self._windows[pick], Need.CALLBACK, False
                return line("callback_confirm", window=self._window[2])
            if yes is False:
                self._drop()
                return line("write_cancelled")
        if self._is_new_request(said) or self._unclear:
            self._unsure_write = self._pending if need is Need.AGAIN else None  # it may have been saved: a new try must use the same key
            self._drop()
            return None
        self._unclear = True
        return self._ask_again(need)

    def _is_new_request(self, said) -> bool:
        return bool(BYE.match(said) or any(p.search(said) for p in (PERSON, LEGAL, PAYMENT, TICKET, CALLBACK)) or STATUS.search(said) and MINE.search(said)
                    or self._approved.answer(said) or self._approved.guide(said))

    def _ask_again(self, need) -> Act:
        return {
            Need.ORDER: lambda: line("verify_order", wants=Kind.ORDER), Need.PHONE: lambda: line("verify_phone", wants=Kind.PHONE),
            Need.CALLBACK_PHONE: lambda: line("callback_phone", wants=Kind.PHONE), Need.PERSON: lambda: line("person_offer"),
            Need.TICKET: lambda: line("ticket_confirm", topic=self._topics[self._topic]), Need.TWO_FAILED: lambda: line("guide_two_failed"),
            Need.WINDOW: lambda: line("callback_choice", first=self._windows[0][2], second=self._windows[1][2]),
            Need.CALLBACK: lambda: line("callback_confirm", window=self._window[2]), Need.AGAIN: lambda: line("write_unknown"),
        }[need]()

    def _picked(self, said) -> int | None:
        text = said.lower()
        first, second = (bool(re.search(p, text)) for p in (r"\b(?:first|earlier|former)\b", r"\b(?:second|later|latter|other|last)\b"))
        if first != second:
            return 0 if first else 1
        a, b = (set(re.findall(r"[a-z]+", w[2])) - {"between", "and", "in", "the", "on"} for w in self._windows)
        hits = [len((x - y) & set(re.findall(r"[a-z]+", text))) for x, y in ((a, b), (b, a))]
        return None if hits[0] == hits[1] else int(hits[1] > hits[0])

    # --- confirmed numbers
    @property
    def wants(self) -> Kind | None:
        return {Need.ORDER: Kind.ORDER, Need.PHONE: Kind.PHONE, Need.CALLBACK_PHONE: Kind.PHONE}.get(self.need)

    async def numbers(self, said: str, got: list[tuple[Kind, str | None]]) -> Act:
        """The caller's sentence, and the numbers in it as the caller confirmed them. None: could not be captured."""
        self._sources.append(said)
        if danger(said):
            self._drop()
            return line("danger")
        if any(n is None for _, n in got):
            self._drop()
            return self._offer_person(said)
        for kind, n in got:
            if kind is Kind.ORDER:
                if n != self._order:
                    self._phone = "" if not any(k is Kind.PHONE for k, _ in got) else self._phone
                self._order = n
            else:
                self._phone = n
        if self.need in (Need.WINDOW, Need.CALLBACK) and any(k is Kind.PHONE for k, _ in got):  # a corrected number changes nothing else
            return self._ask_again(self.need)
        if self.need is Need.TICKET:
            return self._ask_again(self.need)
        if self.need is Need.CALLBACK_PHONE or self.need is None and CALLBACK.search(said):
            self._words = self._words or said
            return self._offer_windows()
        if TICKET.search(said) and self.need is None:
            return self._ask_ticket(said)
        if (PERSON.search(said) or PAYMENT.search(said) or LEGAL.search(said)) and self.need is None:
            return self._offer_person(said)
        return await self._status(given=True)

    def llm_down(self, said) -> Act:
        """The LLM cannot be asked. What code answers still works; this turn is not one of those."""
        return self._offer_person(said)

    async def save_keyed_callback(self, phone) -> bool:
        """From the keypad alone, when nobody can be heard: the next free window, and no confirmation by voice."""
        start, end, _ = windows(datetime.fromtimestamp(self._clock(), INDIA), self._hours, self._closed)[0]
        key = f"{self._id}:callback:keys"
        try:
            return await self._tool("schedule_callback", {}, self._store.add_callback, key, phone, start.timestamp(), end.timestamp(), "entered on the keypad")
        except Unavailable:
            try:
                return await self._tool("find_write", {}, self._store.callback, key)
            except Unavailable:
                return False

    async def _status(self, given=False) -> Act:
        """Order number and registered phone together prove who is calling (decision 52). Caller ID never does."""
        if self._order in self._verified and self._order:
            return await self._tell(self._order)
        if self._failed >= CALL_TRIES:
            self._drop()
            return line("verify_locked")
        if not self._order:
            self.need = Need.ORDER
            return line("verify_order", wants=Kind.ORDER)
        if not self._phone:
            self.need = Need.PHONE
            return line("verify_phone", wants=Kind.PHONE)
        number, phone = self._order, self._phone
        try:
            ok = await self._tool("lookup_customer", {"order": number[-2:]}, self._identify, number, phone)
        except Unavailable:
            self._drop()
            return line("info_unavailable")
        self.need = None
        if ok:
            self._verified.add(number)
            return await self._tell(number)
        self._order = self._phone = ""
        self._failed += 1
        if ok is None or self._failed >= CALL_TRIES:
            self._failed = CALL_TRIES
            return line("verify_locked")
        self.need = Need.ORDER
        return line("verify_failed", wants=Kind.ORDER)

    def _identify(self, number, phone) -> bool | None:
        """True, False, or None when locked out. Does the same work whether the order is missing or the phone is wrong."""
        _, for_order, all_ = self._store.attempts(number, self._id, self._clock() - 86400)
        row = self._store.order(number)
        mine = self._store.add_attempt(number, self._id)  # before anything is known, so that a database that cannot count reveals nothing
        same = hmac.compare_digest((row[0] if row else "0" * 10).encode(), phone.encode())
        locked = for_order >= ORDER_TRIES or all_ >= BUSINESS_TRIES
        if row and same and not locked:
            self._store.remove_attempt(mine)
            return True
        return None if locked else False

    async def _tell(self, number) -> Act:
        self.need = None
        try:
            row = await self._tool("lookup_order", {"order": number[-2:]}, self._store.order, number)
        except Unavailable:
            return line("info_unavailable")
        if not row:
            return line("info_unavailable")
        _, status, due = row
        if due and status not in ("delivered", "cancelled"):
            return line("order_status", status=self._statuses[status], day=spoken_day(date.fromisoformat(due)))
        return line("order_status_no_day", status=self._statuses[status])

    # --- people, tickets and callbacks
    def _offer_person(self, said) -> Act:
        self.guide, self.need, self._words, self._unclear = None, Need.PERSON, said, False
        return line("person_offer")

    def _ask_ticket(self, said) -> Act:
        self.guide, self.need, self._words, self._unclear = None, Need.TICKET, said, False
        self._topic = next((t for t, p in TOPICS if re.search(rf"\b(?:{p})", said, re.I)), "other")
        self._new_write("ticket")
        return line("ticket_confirm", topic=self._topics[self._topic])

    def _ask_callback(self, said, keep=False) -> Act:
        self.guide, self._unclear = None, False
        if not keep:
            self._words = said
        if not self._phone:
            self.need = Need.CALLBACK_PHONE
            return line("callback_phone", wants=Kind.PHONE)
        return self._offer_windows()

    def _new_write(self, what):
        unsure, self._unsure_write = self._unsure_write, None
        if unsure and unsure[0] == what:
            self._pending = unsure
            return
        self._writes += 1
        self._pending = (what, f"{self._id}:{what}:{self._writes}")

    def _offer_windows(self) -> Act:
        self._windows = windows(datetime.fromtimestamp(self._clock(), INDIA), self._hours, self._closed)
        self._new_write("callback")
        self.need, self._unclear = Need.WINDOW, False
        return line("callback_choice", first=self._windows[0][2], second=self._windows[1][2])

    async def _write(self) -> Act:
        """Says it is done only once the database says so. The key makes a repeat harmless."""
        what, key = self._pending
        again = self.need is Need.AGAIN
        try:
            if what == "ticket":
                order = self._order or None
                number = await self._tool("create_ticket", {"topic": self._topic}, self._store.add_ticket, key, self._topic, self._words[:500], order,
                                          bool(order and order in self._verified))
                self._drop()
                return line("ticket_done", digits=" ".join(SAY[int(d)] for d in number))
            start, end, spoken = self._window
            await self._tool("schedule_callback", {}, self._store.add_callback, key, self._phone, start.timestamp(), end.timestamp(), self._words[:500])
            self._drop()
            return line("callback_done", window=spoken)
        except Unavailable as e:
            slow = str(e) == "too slow"
        try:  # it may have been saved all the same
            found = await self._tool("find_write", {}, self._store.ticket if what == "ticket" else self._store.callback, key)
            if found:
                spoken = self._window[2] if what == "callback" else ""
                self._drop()
                return line("ticket_done", digits=" ".join(SAY[int(d)] for d in found)) if what == "ticket" else line("callback_done", window=spoken)
        except Unavailable:
            slow = True
        if again:
            self._drop()
            return line("write_gave_up")
        self.need = Need.AGAIN
        return line("write_unknown" if slow else "write_failed")
