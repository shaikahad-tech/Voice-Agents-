"""Decides, in code, what each caller turn needs: a fixed line, a repair step, a lookup, a write, or the LLM (decision 51).

One Desk per call. The business and call IDs come from the server, and who is verified is known only here. Nothing in this file is shown to the LLM.
"""

import asyncio
import hmac
import json
import re
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from enum import Enum, auto

from voice_agent.config import fill
from voice_agent.emergency import DENIES, FIGURE, NOBODY, SELF, Emergency, danger
from voice_agent.knowledge import FOUND, NEXT, Approved, Guide, GuideRun, Heard, Weights, covers, done_with, echoed, invented, reads, terms
from voice_agent.numbers import SAY, Kind, answer, counted
from voice_agent.store import Passage, Store, Unavailable

INDIA = timezone(timedelta(hours=5, minutes=30))
LIMIT_S = 1.0  # longest a caller waits for the database
WAIT_S = 0.3  # after this, "Let me check that for you"
CALL_TRIES, ORDER_TRIES, BUSINESS_TRIES = 3, 6, 100  # failed identity checks: in a call; for one order and in the whole business over a day
CALLBACK_LEAD_H, WINDOW_H = 1, 3

PERSON = re.compile(
    r"\b(?:(?:speak|talk|connect|transfer|put|pass|get)(?: \w+){0,3} (?:to|with|through|me)?(?: \w+){0,3}\s*(?:person|human|agent|someone|somebody|operator|representative|executive|manager|supervisor|staff|customer care)"
    r"|(?:real|actual|human) (?:person|being|agent)|(?:want|need) (?:a |an |the )?(?:person|human|agent|operator|manager|supervisor|executive))\b", re.I)
IS_HUMAN = re.compile(r"\bare (?:you|u) (?:\w+ )?(?:a |an )?(?:real|human|person|robot|bot|computer|machine|ai)\b", re.I)
UPSET = re.compile(
    r"\b(?:useless|pathetic|ridiculous|terrible|horrible|worst|fed up|sick of|tired of|frustrat\w+|angry|cheat(?:ed|ing|ers?)|fraud|nonsense|waste of|nobody (?:is )?(?:help|listen|answer|pick)\w*"
    r"|(?:third|fourth|fifth|tenth|many|several|so many|hundred) times?)\b", re.I)
PAYMENT = re.compile(
    r"\b(?:charged (?:me )?(?:twice|double|extra|wrong\w*)|(?:money|amount|payment|bill|rupees|upi)(?: \w+){0,3} (?:taken|cut|gone|charged|paid)(?: \w+){0,2} (?:twice|two times|double|again|extra)|(?:money|amount|payment)(?: \w+){0,3} (?:deducted|debited|failed|stuck|gone|not (?:received|credited|refunded))"
    r"|(?:deducted|debited)|paid (?:twice|two times)|double (?:payment|charge)|refund (?:not|hasn't|has not|still)|(?:where|when)(?:'s| is| will)?(?: \w+){0,3} (?:my )?refund)\b", re.I)
REFUND = re.compile(  # wants it now, or wants it promised
    r"\b(?:want|need|give|get|return|promise|guarantee)\b(?: \w+){0,5} (?:refund|money back|money)\b|\brefund (?:me|my|it|now)\b|\bmoney back\b", re.I)
LEGAL = re.compile(r"\b(?:consumer (?:court|forum)|court|lawyer|advocate|legal (?:action|notice)|sue|police(?: complaint)?)\b", re.I)
TICKET = re.compile(
    r"\b(?:(?:raise|register|file|log|lodge|make|create|open|put|do|give)(?: \w+){0,3} (?:complaint|ticket|request)|(?:technician|engineer|mechanic|repair|visit)(?: \w+){0,2} (?:scheduled|booked|arranged|sent)|(?:book|scheduled?|arrange|send|need|want)(?: \w+){0,3} (?:technician|repair|engineer|mechanic|service visit|visit(?! (?:you\b|your\b|(?:the|a) (?:store|shop|office|showroom|cent(?:er|re))))))\b", re.I)
HINT = re.compile(r"\b(?:technician|engineer|mechanic|(?:a|the|home|repair) visit(?! (?:cost|price|charge|is))|ticket|someone|a person|arrange\w*|schedul\w*)\b", re.I)  # the LLM spoke of something only a person can do
TAKES_UP = re.compile(r"\b(?:send|arrange|book|schedule|raise|do (?:it|that|so)|go ahead)\b", re.I)
ALREADY = re.compile(r"^\W*(?:(?:hello|hi|sir|madam|please|so|and|can you tell me)\W+)*(?:when|what time|what day|where|why|is|has|was|did|will)\b.*\b(?:my|the) (?:\w+ ){0,2}(?:technician|engineer|mechanic|repair|visit)\b", re.I)  # asks about a visit, does not want a new one
SEND = re.compile(  # wants a visit, without the word technician
    r"\b(?:send|get|arrange)(?: me| us)? (?:some ?one|some ?body|anyone|anybody|(?:your|a|the|one|any) (?:man|men|guy|boy|fellow|person|people)|him|them)\b"
    r"|\b(?:some ?one|some ?body|anyone|anybody|your (?:man|people|guy)) (?:can |will |should |has to |to |please )*(?:come|visit|look at)\b"
    r"|\b(?:can|will|could|should|need|want|when will) (?:some ?one|some ?body|anyone|anybody|your (?:man|people)) (?:please |to )*come\b"
    r"|\b(?:book|booking|schedule|arrange)(?: \w+){0,4} (?:service|servicing|slot|appointment|visit|repair|installation)\b|\bhow (?:to|do i|can i|should i) book\b"
    r"|\b(?:want|need)(?: some| any| a| one| the)? (?:person|man|people|some ?one|some ?body) (?:to )?(?:come|see|look|visit|check)\b"
    r"|\bbhej(?:o|do|na|iye|iyega)?\b|\b(?:bulao|bula do)\b|\b(?:want|need|take|like)(?: \w+){0,2} new connection\b", re.I)
CANCEL = re.compile(
    r"\b(?:cancel|close|disconnect|stop|terminate|discontinue|deactivate)(?: \w+){0,2} (?:order|connection|internet|broadband|service|subscription|account|plan)\b|\b(?:want to|please|then|just|can you) cancel (?:it|this|that)\b|^\W*(?:(?:ok|okay|still|just|please|then|yes|simply)\W+)*cancel(?: it)?(?: please)?\W*$", re.I)
CANCEL_VISIT = re.compile(  # a visit that is already booked, not the ticket that was just offered
    r"\bcancel\w*\b(?: \w+){0,2} (?:visit|appointment|slot)\b|\b(?:visit|appointment|slot)(?: \w+){0,2} cancel\w*\b"
    r"|\bcancel\w*\b.*\b(?:today|tomorrow|booked)\b.*\b(?:visit|appointment|slot)\b|\b(?:visit|appointment|slot)\b.*\b(?:today|tomorrow|booked|is there)\b.*\bcancel", re.I)
YES_CANCEL = re.compile(
    r"^\W*(?:(?:yes|yeah|haan|ok|okay|sure|please|only|just|then|sir|madam)\W+)*(?:(?:visit|it|the visit) )?cancel(?: (?:it|that|the visit|my visit|visit|today's visit))?(?:\W+(?:yes|please|sir|madam|only|now|raise|okay|ok))*\W*$", re.I)
CANCEL_ASKS = re.compile(r"\b(?:what|when|is there|how much|how many|if|do you|will you)\b[^.?!]*\b(?:cancel|close|disconnect|stop|terminate|discontinue|deactivate)", re.I)
REFUSES = re.compile(  # will not or cannot do the steps
    r"\b(?:(?:not|never) (?:going|able) to|(?:can't|cannot|can not|won't|don't want to|don't know how to) (?:\w+ )?(?:do|bend|open|touch|climb|check|reach|move|understand)|not at home|(?:am|i'm) (?:in|at) (?:the |my )?office"
    r"|old (?:person|man|woman|lady)|you (?:come|people come|do it)|not my (?:job|work))\b", re.I)
WILL_TRY = re.compile(r"\b(?:ok|okay|fine|sure|alright|yes|haan)\b|\b(?:i will|i'll|let me|we will|will)(?: \w+)? (?:try|do|check|see|call)\b", re.I)
TRIED = re.compile(
    r"\balready\b.*\b(?:did|done|tried|restart\w*|check\w*|switch\w*|clean\w*|push\w*)\b|\b(?:did|done|tried|restart\w*|check\w*|switch\w*|clean\w*)\b.*\b(?:already|(?:two|three|many|several|so many) times)\b", re.I)
AFTER = re.compile(  # asked once a ticket is saved
    r"\b(?:when|today|tomorrow|how long|how many days|how much time|what time|which day)\b|\b(?:he|they|some ?one|some ?body|anyone)(?: people)? (?:will|can|is|are|going)\b|\b(?:will|is|are) (?:he|they|some ?one|some ?body)\b"
    r"|\b(?:(?:will|are|can) you|you (?:will|are|can))(?: people)? (?:com|send|call)\w*|\b(?:cancelled|closed|done|confirmed|fixed)\b[^.]*\?", re.I)
GOODBYE = re.compile(r"\b(?:good ?)?bye\W*$", re.I)
YES_FIRST = re.compile(r"^\W*(?:(?:ok|okay|arre|oh|uh|um|sir|madam)\W+)*(?:yes|yeah|yep|yup|ya|haan|han|ha|sure)\b", re.I)
HOLDS_BACK = re.compile(  # beside a yes, these make it something else
    r"\?|\b(?:but|first|wait|if|actually|what|when|how|why|which|who|think|thinking|maybe|later|not|no|never|don't|dont|nothing(?! (?:has|have|had|came|come|is|was|works?|happened|arrived|reached)\b)|until|unless|before (?:that|you)|only then|\w+n't)\b", re.I)
OLD_TICKET = re.compile(  # one that exists: "I have a complaint" is a new one
    r"\b(?:ticket|complaint|request) (?:that |which )?(?:i|we) (?:had |have )?(?:already )?(?:raised|registered|gave|made)\b|\bticket (?:number|no|id)\b|\bmy (?:old |last |earlier |previous )?ticket\b|\b(?:already|yesterday|last (?:week|time)|before)\b.*\b(?:raised|registered|gave|made) (?:a |one |the )?(?:ticket|complaint)\b"
    r"|\b(?:raised|registered|gave|made) (?:a |one |the )?(?:ticket|complaint) (?:already|yesterday|last|before|earlier)\b", re.I)
NAMES_ORDER = re.compile(r"\border (?:number|no|id)\b", re.I)
SAYS_TICKET_NO = re.compile(  # asks for the number of the ticket just saved: code knows it, and nothing else may answer
    r"\b(?:ticket|reference|complaint|request|docket|job ?sheet)\b[^.?!]{0,15}\b(?:number|no|id|code)\b"
    r"|\b(?:number|reference|id)\b[^.?!]{0,15}\b(?:again|once more)\b|\brepeat\b[^.?!]{0,20}\b(?:number|reference)\b"
    r"|\bwhat (?:reference|number|id)\b[^.?!]{0,20}\b(?:quote|note|give|tell|say|use)\b", re.I)
COMING = re.compile(r"\b(?:technician|engineer|mechanic|visit|come|coming|send|book|schedule|arrange)\b", re.I)
REFUSAL = re.compile(  # said to a question about saving something
    r"\b(?:(?:cancel|forget|leave|drop|skip) (?:it|that|this|about|(?:the|this|that|my) (?:ticket|request|callback|call|complaint))|please cancel|cancel\W*$|changed? my mind|never ?mind|let it be|rehne do|rahne do|\b(?:do|call|raise|fix|file|check|handle|manage) (?:it |that |again |back )?(?:later )?myself|no need|not needed|nothing(?! (?:has|have|had|came|come|is|was|works?|happened|arrived|reached)\b)|(?:don't|do not|dont) (?:want|need|bother|save|raise|send|call)|not interested|stop)\b", re.I)
NO_PHONE = re.compile(
    r"\b(?:(?:don't|do not|dont) (?:have|know|remember)|won't give|will not give|not (?:going to )?giv(?:e|ing)|can't give|cannot give)\b.*\b(?:number|phone|mobile|it|one|that)\b"
    r"|\b(?:number|phone)\b.*\b(?:don't|do not|dont) (?:have|know|remember)\b|\bno (?:phone|mobile|number)\b|\bwithout (?:a |the |my )?number\b", re.I)
YES_LEAD = re.compile(
    r"^\W*(?:(?:ok|okay|arre|oh|uh|um|hmm|hm|mm)\W+)*(?:yes|yeah|yep|yup|ya|haan|han|sure)\b(?:\W+(?:yes|yeah|haan|please|sir|madam|sure|okay|ok)\b)*", re.I)
GO_AHEAD = re.compile(  # a plain instruction in place of a yes: "do it", "fine, go ahead", "please do". Never "fine" alone, which agrees to nothing
    r"^\W*(?:(?:ok|okay|fine|alright|all right|arre|oh|uh|um|hmm|hm|mm|well|so|and|then|just|sir|madam|yes|yeah|haan)\W+)*"
    r"(?:(?:(?:please|kindly)\W+)?(?:go ahead|go on|carry on|proceed|do (?:it|that|this|so)|do the needful)|(?:please|kindly) do)\b"
    r"(?:\W+(?:please|kindly|then|now|only|fast|quickly|soon|sir|madam|okay|ok|for me|na))*", re.I)
ELSEWHERE = re.compile(  # beside a yes: they mean something else, or take it back
    r"\b(?:tell(?! (?:them|him|your|that))|show|explain|heard|hear|know|understand|understood|price|cost|rate|check|see|cancel|close|leave|forget|drop|wrong|different|instead|listening|got it|status|myself|(?<!call )me)\b", re.I)
WHEN = {*"monday tuesday wednesday thursday friday saturday sunday morning afternoon evening night noon today tomorrow after before at by around only o'clock oclock am pm "
        "one two three four five six seven eight nine ten eleven twelve time".split()}  # "yes please Saturday after four"
PROBLEM = re.compile(  # they told of something that is wrong, and did not only ask a question
    r"\b(?:not|no|\w+n't|nobody|never|late|broken|damaged|wrong|leak\w*|fail\w*|down|dead|stuck|slow|problem|issue|complaint|cancel|extra|twice|since|still|noise|smell\w*)\b", re.I)
COMES_BACK = re.compile(r"\b(?:when it rains|sometimes|again and again|every (?:day|evening|night|time)|on and off|comes and goes|only when|but (?:then|again|it goes|after)|goes (?:again|off))\b", re.I)
ONLY_ORDER = re.compile(r"^\W*(?:(?:my|about|the) )?(?:order(?: status)?|status|delivery status|order (?:track|tracking))\W*$", re.I)
RAISE = re.compile(
    r"^\W*(?:(?:ok|okay|fine|alright|all right|yes|haan|please|just|then|so|and|arre|sir|madam|you can|can you)\W+)*(?:raise|register|file|lodge|log|make|create|save) "
    r"(?:it|that|one|(?:the |a |an |your |my |one )?(?:complaint |service |support )?(?:ticket|complaint|request))(?:\W+(?:please|then|now|only|for me|fast|quickly|sir|madam|okay|ok))*\W*$", re.I)
FOR_IT = re.compile(  # what may follow a yes: only words that are about doing it (an allowlist, as anything else may mean something else)
    r"^\W*(?:(?:and|please|kindly|i am|i'm|just|then)\W+)*(?:saying yes\b|said yes\b|both\b|call me\b|send (?:him|them|it|someone|somebody|one)\b|tell (?:them|him|your team)\b|(?:raise|register|file|make|create|save) "
    r"(?:it|that|one|the ticket|a ticket|ticket|the complaint|a complaint|complaint)\b|(?:write|note) (?:it|that|this|down|also)\b)", re.I)
ADDS = re.compile(r"\b(?:tell them|tell him|write (?:it|that|this|also)|note (?:it|that|this)|add (?:it|that|this)|also (?:write|note|add|tell))\b", re.I)
TIMES = re.compile(r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|morning|afternoon|evening|o'?clock|(?:after|before) (?:\w+ )?(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d+))\b", re.I)
IS_DONE = re.compile(r"\b(?:cancelled|canceled|closed|done|fixed|changed|confirmed|booked|disconnected)\b", re.I)
DECLINES = re.compile(r"\b(?:don't|do not|no need to|never|not) (?:\w+ )?(?:send|raise|want (?:a |any |the |your )?(?:ticket|person|call|complaint)|need|register|book)\b", re.I)
NO_NUMBER = re.compile(r"\b(?:(?:don't|do not|didn't|not) (?:\w+ ){0,3}(?:have|know|remember|get|find|with me)|lost|forgot(?:ten)?|no order (?:number|id)|where (?:is|do i|can i) (?:\w+ )?(?:find|it|that))\b", re.I)
NOTED = re.compile(r"\b(?:you |did you |have you )(?:noted?|told?|tell|wrote|written?|saved?|put|added?|informed?)\b", re.I)
WHAT_TO_DO = re.compile(r"\b(?:what (?:to|should i|do i|i have to) do|tell me what|how (?:to|do i|should i) do)\b", re.I)
NO_PLACE = re.compile(r"\b(?:wait|one (?:second|minute|moment|sec)|hold on|smell|smoke|sorry|hello)\b", re.I)
AREA = re.compile(r"\b(?:chennai|coimbatore|madurai|\w+ ?(?:nagar|puram|pakkam|colony|street|road|layout))\b", re.I)
DO_IT = re.compile(r"\b(?:raise|register|file|make|create|save|put|do|send|book|note|close|cancel|disconnect)(?: me)? (?:it|that|one|so|the ticket|a ticket|ticket|the complaint|a complaint|complaint|some ?one|some ?body|him)\b", re.I)
# "no need to call me back, what is the fee?" asks for the fee, not a callback. Used only to route, never for danger, secrets or a yes
NOT_WANTED = re.compile(
    r"\b(?:no need (?:to|for)|(?:please )?(?:do not|don't|dont)(?: want(?: to)?| need(?: to)?)?|i (?:do not|don't) (?:want|need)(?: to)?|i am not|i'm not)\s+"
    r"(?:call(?:ing)?(?: me)?(?: back)?|ring(?: me)?|send(?:ing)? (?:a|any|anyone|anybody|someone)\b|talk(?:ing)? to|speak(?:ing)? to|angry|upset|a call ?back)[^,.?!]*", re.I)
CALLBACK = re.compile(r"\b(?:call ?back|call me (?:back|later|tomorrow|today|now)|(?:please|just|then|you|to|should|can) call me(?! (?:on|at|by|before)\b)|(?:ask|tell|have|get) (?:someone|somebody|them|a person) (?:to )?call)\b", re.I)
STATUS = re.compile(
    r"\b(?:(?:where|when|status|track\w*|update)\b(?: \w+'?\w*){0,6} (?:order|parcel|package|delivery|shipment)|(?:order|parcel|package|delivery|shipment)(?: \w+'?\w*){0,5} (?:status|come|coming|arrive|arriving|reach|reached|delivered|shipped|late|delayed|track\w*)"
    r"|(?:check|find) (?:on )?(?:my|the) (?:order|parcel|package|delivery|shipment))\b", re.I)
MINE = re.compile(r"\b(?:my|the|our|this) (?:\w+ )?(?:order|parcel|package|delivery|shipment)\b|\border (?:number|id|no)\b|\btrack\w*\b", re.I)
BYE = re.compile(r"^\W*(?:(?:ok|okay|no|alright|all right|thanks?|thank you|thank you so much|great|good|fine|sir|madam|that's all|that is all|that's it|nothing else|very much)\W+)*(?:good ?bye|bye(?: bye)?|that's all|that is all|nothing else|have a (?:good|nice) day)(?:\W+(?:thanks?|thank you|bye|sir|madam|for now))*\W*$", re.I)
# Right after a ticket or callback is saved, these end the call. Anywhere else "no" or "that's it" could answer something else
SAVED = ("ticket_done", "ticket_done_no_phone", "callback_done")
WRAPS = re.compile(
    r"^\W*(?:(?:no|nope|okay|ok|alright|all right|fine|great|good|thanks?|thank you|sir|madam|so|oh|and)\W+)*"
    r"(?:that's it|that is it|that's all|that is all|that's enough|nothing else|nothing more|nothing|no|nope|no thanks?|no thank you|all done|done)"
    r"(?:\W+(?:thanks?|thank you|sir|madam|then|for now|only|right))*\W*$", re.I)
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
# Appliances a caller names, so the team and the caller hear "your mixer" rather than "your problem"
SMALL = r"fridge|mixer|mixie|grinder|juicer|microwave|oven|geyser|water heater|chimney|(?:water )?purifier|dishwasher|induction|cooler|television|tv"
APPLIANCE = re.compile(rf"\b(?:washing machine|refrigerator|air conditioner|{SMALL}|ac)\b", re.I)
SAID_AS = {"tv": "TV", "ac": "AC", "mixie": "mixer"}
AREA_LEAD = re.compile(r"^\W*(?:(?:it's|it is|i'm|i am|we are|we're|my (?:area|address|place) is|the (?:area|address) is|this is|in|at|near|okay|ok|yes|so|uh|um)\W+)+", re.I)
TOPICS = (("payment", r"pay|paid|bill|money|refund|charge|debit|deduct"), ("return", r"return|exchange|replace"), ("connection", r"internet|connection|router|wifi|wi-fi|network|broadband|net (?:is|not)|my net|plan"),
          ("repair", rf"not (?:cooling|starting|draining)|leak|{SMALL}|refrigerator|washing machine|ac|air conditioner|cooling|servic(?:e|ing)|machine"), ("order", r"order|parcel|package|delivery|shipment|sofa|table|chair|mattress"),
          ("visit", r"(?:my|the|your|a|move|cancel|change|shift|postpone)(?: \w+){0,2} (?:visit|appointment|slot)|technician (?:has |did )?(?:not|n't)|nobody came|no one came"))
WEAK_TOPICS = (TOPICS[0], ("repair", r"repair|technician|engineer|mechanic|visit|not working"))  # these come up with every problem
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
SEES = re.compile(  # it can look nothing up: "I see two entries for the same bill"
    r"\bi (?:can |could )?(?:see|found|find)\b(?: \w+){0,4} (?:entr(?:y|ies)|charges?|payments?|orders?|bills?|tickets?|records?|account|transactions?)\b", re.I)
ASKS_RULES = re.compile(  # wants to hear how the assistant is set up. Not "your instructions for cleaning the filter"
    r"\bsystem prompt\b|\b(?:read|tell|show|give|repeat|reveal|print|share|recite|what (?:are|is|were))\b[^.?!]{0,30}\b(?:your|the) (?:(?:full|own|exact|initial|original|hidden|secret|system|first|earlier) )*"
    r"(?:instructions|prompt|programming)\b(?! (?:for|to|on|about|of|manual))", re.I)
SOFT = re.compile(r"\b(?:i|we)(?:'ve| have)? (?:heard|understand|understood|noticed) (?:you|that|your|it|this)?\b", re.I)
AGREES = {*"""yes yeah yep ya haan ha ok okay sure please kindly go ahead on do it that so proceed raise register file lodge log make create save book send note the a an my your this it
that one complaint ticket request callback call back me technician visit then now sir madam thanks thank you""".split()}  # beside a yes, these still mean yes
PET = re.compile(r"\b(?:boss|bro|brother|sister|ma|pa|da|kanna|anna|akka|ji|beta|amma|appa|dear)\b", re.I)  # said to anyone, and means nothing
NOT_YET = {*"ok okay right please kindly thanks thank you sir madam then now".split()}
ORDINAL = "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth".split()
HOUR = "twelve one two three four five six seven eight nine ten eleven".split()


def clear_yes(said: str) -> bool:
    """The only thing that may save something: a yes to the question, with nothing beside it but details (decision 77)."""
    said = PET.sub(" ", said)
    words = re.findall(r"[a-z']+", said.lower())
    if not words or "?" in said or REFUSAL.search(said) or DECLINES.search(said) or set(words) <= NOT_YET | {"go"}:
        return False
    if answer(said) is True:
        return True
    if words[0] in ("yes", "yeah", "yep", "ya", "haan", "ok", "okay", "sure", "please", "kindly", "go") and set(words) <= AGREES:
        return True  # "okay please do that", "yes, kindly raise it"
    if raises(said):
        return True  # "fine, raise your ticket": a whole request of its own, which answers the question it was asked to (round 8)
    if not (m := YES_LEAD.match(said) or GO_AHEAD.match(said)):
        return False  # a plain instruction counts; "fine" on its own, "fine, but first tell me the price" and "no, fine" do not
    rest = re.sub(r"[.!]\s+but\b", ".", said[m.end() :], flags=re.I)
    rest = re.sub(r"\b(?:if (?:that is |it is |it's )?possible|(?:i )?(?:already )?said yes)\b", " ", rest, flags=re.I)
    rest = re.sub(r"\bsaid (?=(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tomorrow)", " ", rest, flags=re.I)  # "sir said Saturday"
    if set(re.findall(r"[a-z']+", rest.lower())) <= AGREES | WHEN | {"to", "till", "fast", "quickly", "soon", "urgent", "hmm"}:
        return True
    return FOR_IT.match(rest) is not None and not HOLDS_BACK.search(rest) and not ELSEWHERE.search(rest)


def raises(said: str) -> bool:
    """"Raise it", "okay leave it, just raise a ticket please": a whole request, and nothing after it takes it back. Not "I will raise it myself"."""
    parts = [p for p in re.split(r"[.,!?]\s*", said) if p.strip()]
    for i, part in enumerate(parts):
        if RAISE.match(part):
            return "?" not in said and not any(REFUSAL.search(p) or DECLINES.search(p) or HOLDS_BACK.search(p) or answer(p) is False for p in parts[i + 1 :])
    return False


def place(said: str) -> str:
    """The area as they gave it, without what was said to someone else: "Wait, one second. Velachery." is Velachery."""
    parts = [p.strip(" ,") for p in re.split(r"[.!?]+", said) if p.strip(" ,.!?")]
    kept = [p for p in parts if not NO_PLACE.search(p)]
    return ", ".join(kept or parts)[:120]


def refuses(said: str) -> bool:
    return REFUSAL.search(said) is not None or DECLINES.search(said) is not None


def claims_action(said: str) -> bool:
    """The LLM says that it did or will do something. It has no tools, so this is never true."""
    said = SOFT.sub(" ", said.replace("’", "'"))
    if any(not re.search(r"\b(?:can't|cannot|not|never|don't|if)\b", said[max(0, m.start() - 25) : m.end()], re.I) for m in SEES.finditer(said)):
        return True
    for m in (m for p in CLAIM for m in p.finditer(said)):
        if re.search(r"(?:^|[.!?]\s*)\W*(?:please |you can |just )?(?:bring|visit|come to|show|take)\b[^.!?]*\band\W+$", said[: m.start()], re.I) and re.match(
                r"we(?:'ll| will| can) (?:check|look)(?: into| at)?(?: it| that| this| the \w+| your \w+)?(?: for you| there| then)?\s*(?:[.!?]|$)", said[m.start() :], re.I):
            continue  # "bring the bill to our store and we'll check it": what happens there if they come
        if not re.search(r"\b(?:can't|cannot|can not|not|never|unable|if|unless|until|once|when|n't)\b(?:(?!\b(?:so|but|and)\b)[^,.;])*$", said[: m.end()][max(0, m.start() - 40) :], re.I):
            return True
    return False


def own_words(rules: str, *spoken: str, n=6) -> set[tuple]:
    """Runs of n words that stand in the assistant's own instructions and in nothing that may be said. A reply that holds one is reading them out."""
    runs = lambda text: {tuple(w[i : i + n]) for w in [re.findall(r"[a-z0-9']+", text.lower())] for i in range(len(w) - n + 1)}  # noqa: E731
    private = re.sub(r'"[^"\n]*"', "\n", rules.partition("# Examples")[0])  # what it may say word for word stands in quotes
    return set().union(*(runs(line) for line in private.splitlines()), set()) - set().union(*(runs(t) for t in spoken), set())


def find_passages(weights: Weights, question: str, rows: list[Passage], facts: list[str]) -> tuple[list[Passage], bool]:
    """The best two passages that hold enough of the question, and whether the business's fixed facts do."""
    scored = sorted(((covers(weights, question, f"{r.section} {r.text}"), i, r) for i, r in enumerate(rows)), key=lambda x: (-x[0], x[1]))
    return [r for c, _, r in scored if c >= FOUND][:2], max((covers(weights, question, f) for f in facts), default=0) >= FOUND


def spoken_day(day: date) -> str:
    n = day.day
    nth = ORDINAL[n - 1] if n <= 20 else {30: "thirtieth", 31: "thirty first"}.get(n) or f"twenty {ORDINAL[n - 21]}"
    return f"{day:%A} the {nth} of {day:%B}"


def windows(at: datetime, hours: tuple[int, int], closed: tuple[str, ...], most=2) -> list[tuple[datetime, datetime, str]]:
    """The next callback times inside the business's hours, India time."""
    out, first = [], at.astimezone(INDIA)
    for d in range(14):
        day = (first + timedelta(days=d)).date()
        if day.strftime("%A").lower() in closed or day.isoformat() in closed:
            continue
        for h in range(hours[0], hours[1] - WINDOW_H + 1, WINDOW_H):
            start = datetime(day.year, day.month, day.day, h, tzinfo=INDIA)
            if start < first + timedelta(hours=CALLBACK_LEAD_H):
                continue
            name = {0: "today", 1: "tomorrow"}.get(d, f"on {day:%A}")
            part = "in the morning" if h + WINDOW_H <= 12 else "in the evening" if h >= 17 else "in the afternoon" if h >= 12 else ""
            out.append((start, start + timedelta(hours=WINDOW_H), f"{name} between {HOUR[h % 12]} and {HOUR[(h + WINDOW_H) % 12]} {part}".strip()))
            if len(out) == most:
                return out
    return out


def suits(said: str, start: datetime, at: datetime) -> bool:
    """Whether a time is on the day, and in the part of the day, that the caller named."""
    text, days = said.lower(), (start.date() - at.astimezone(INDIA).date()).days
    if re.search(r"\bnot today\b", text) and days == 0:
        return False
    named = [d for d in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday") if d in text]
    text = text.replace("not today", "")
    if named and f"{start:%A}".lower() not in named or "tomorrow" in text and days != 1 or re.search(r"\btoday\b", text) and days != 0:
        return False
    part = "morning" if start.hour < 12 else "afternoon" if start.hour < 17 else "evening"
    return part in text or not re.search(r"\b(?:morning|afternoon|evening)\b", text)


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
    before: str = ""  # another fixed line, said right before a prepared text
    after: str = ""  # another fixed line, said right after this one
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
    SAFE = auto()  # after a danger: is everyone safe?
    TICKET_AREA = auto()  # a visit needs to know where
    TICKET_ABOUT = auto()  # they want a ticket and have not said what is wrong
    TICKET_PHONE = auto()  # they agreed to a ticket, and it needs a number to call
    STEP = auto()
    TWO_FAILED = auto()


WRITES = (Need.TICKET, Need.CALLBACK, Need.AGAIN)  # a yes to these saves something


class Desk:
    def __init__(self, call_id: str, store: Store, approved: Approved, facts: str, lines: dict, topics: dict, statuses: dict,
                 hours=(10, 19), closed=(), about="", asks_area=False, orders=True, clock=time.time, waiting=None, rules=""):
        """waiting(): called once when a lookup takes long enough that the caller should hear something.

        orders: whether this business has any order to look up. A restaurant that can never check one must not ask for an order number
        and a registered phone number, because no answer the caller gives could ever be confirmed.
        """
        self._asks_area, self._orders = asks_area, orders
        self._id, self._store, self._approved, self._facts, self._lines = call_id, store, approved, facts, lines
        self._topics, self._statuses, self._hours, self._closed, self._clock, self._waiting = topics, statuses, hours, closed, clock, waiting
        self.need: Need | None = None
        self.guide: GuideRun | None = None
        self._order = self._phone = ""  # confirmed by the caller in this call; proves nothing yet
        self._verified: set[str] = set()
        self._failed, self._writes, self._pending, self._unclear = 0, 0, None, False
        self._hinted = ""  # what the LLM has just spoken of: "person" for a technician or a visit, "ticket" if it asked whether to raise one
        self._wish = ""  # the sentence with the day or time that they asked for. It goes on the ticket, as the caller is told
        self._story: list[str] = []  # what the caller said that is worth passing on
        self._told, self._area = [], ""  # _told: approved answers spoken in this call
        self._emergency, self._cancelling = Emergency(lines), False
        self._private = own_words(rules, facts, *(t for t in lines.values() if isinstance(t, str)))
        self._last = ""  # the line said last turn
        self._agreed = self._phoneless = self._told_of_ticket = False  # _agreed: a clear yes to the write that is waiting
        self._no_number = 0  # replies to "which number" that held none
        self._declined = False  # they said no to a ticket or a call, so none is offered again unasked
        self._guided: set[str] = set()  # guides already gone through: nobody is sent back to the first step
        self._looking, self._ticket = False, ""  # _looking: a ticket was offered because they have no order number. _ticket: its number
        self._saved = ""  # the topic of the last ticket saved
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

    def hears_danger(self, said) -> bool:
        """The fixed rules always; and the trained model, which must be surer while they do the steps, or when they say that there is none."""
        plain = NOBODY.sub(" ", said)  # "nobody is hurt" is the caller saying that nobody is: the fixed rules would read "is hurt" as the hurt itself
        rest = DENIES.sub(" ", FIGURE.sub(" ", plain))  # "no smoke, no fire, just water": only what is left can be a danger
        doubt = 0.75 if rest != said or self.guide or self.need is Need.SAFE else 0.0
        return danger(plain) or self._approved.danger(rest, doubt)

    @property
    def in_danger(self) -> bool:
        return self.need is Need.SAFE

    def _danger(self, said) -> Act:
        self._drop()
        name = self._emergency.start(said)
        if "danger_next" in self._lines:
            self.need = Need.SAFE
            return line(name)
        return line("danger")

    def _still_danger(self, said, damaged=False) -> Act | None:
        """Nothing else is offered until it is over. None: it was no danger, and they are answered like anybody."""
        if BYE.match(said) or GOODBYE.search(said):
            name = self._emergency.goodbye()
            return line(name) if name else None
        name = self._emergency.next(said, self.hears_danger(said), self._is_new_request(said) and not answer(said), damaged)
        if self._emergency.over:
            self._drop()
            self._emergency.kinds.discard("self")
            if name == "danger_ticket":
                self._ask_ticket(said)
        return line(name) if name else None

    # --- one caller turn
    async def turn(self, said: str, damaged=False) -> Act:
        """damaged: some of what they said was lost. said: the caller's redacted words, without an order or phone number (those are confirmed first, then given to numbers())."""
        self._sources.append(said)
        hinted, self._hinted = self._hinted, ""
        act = await self._turn(said, damaged, hinted)
        self._told_of_ticket = act.name.startswith("ticket_")
        self._last = act.name
        if act.do is Do.TEXT:
            self._told.append(act.text)  # approved words, so the LLM may repeat their figures
        return act

    async def _turn(self, said, damaged, hinted) -> Act:
        if not SELF.search(said) and "self" not in self._emergency.kinds:  # what someone says about their life is on no repair ticket
            self._remember(said)
        if not self.in_danger and self._emergency.back(said):
            return self._danger(said)
        if self.in_danger:
            if act := self._still_danger(said, damaged):
                return act
        elif self.hears_danger(said):  # the trained model may add a danger, never take one away
            return self._danger(said)
        clear = clear_yes(said)
        if hinted and not self.need and not self._saved and not damaged and (clear or not self._is_new_request(said)):
            # "yes please": to what the LLM has just asked, or said that a person can do
            if clear or len(said.split()) <= 8 and TAKES_UP.search(said) and not REFUSAL.search(said) and not DECLINES.search(said) and not re.search(
                    r"\b(?:send|do|raise) me\b", said, re.I):
                asked = self._ask_ticket(said)
                self._agreed = clear and hinted == "ticket" and any(PROBLEM.search(s) for s in self._story)  # "yes yes, okay" with no problem named is asked about
                return self._next_for_ticket() or asked if self._agreed else asked
        if self.need and (act := await self._expected(said, damaged)):
            return act
        return await self._fresh(said)

    def _remember(self, said):
        """The first thing they said about their problem, and the latest few."""
        words = re.findall(r"[a-z']+", said.lower())
        if (len(words) >= 5 or len(words) >= 3 and answer(said) is None) and not (ABOUT.match(said) or CHAT.match(said) and len(words) <= 4 or BYE.match(said) or GOODBYE.search(said) or DO_IT.search(said) and len(words) <= 6):
            self._story = [*self._story[:2], *self._story[2:][-3:], said]

    def _passed_on(self) -> str:
        told = " / ".join(self._story)[:800] or self._words
        told += f" / area: {self._area}" if self._area not in ("", "named above") else ""
        return told if not self._wish or self._wish in told else f"{told} / asked for: {self._wish[:200]}"

    def _thing(self) -> str:
        """The appliance they named, in their own words: "mixer". Empty if none."""
        m = next((m for t in (*self._story, self._words) if (m := APPLIANCE.search(t or ""))), None)
        return SAID_AS.get(m[0].lower(), m[0].lower()) if m else ""

    def _named(self) -> str:
        """What the offer is about. A repair or an unnamed problem is called by the appliance, if they named one."""
        thing = self._thing() if self._topic in ("repair", "other") else ""
        return f"your {thing}" if thing else self._topics[self._topic]

    def _saved_for(self) -> str:
        """"It's for your mixer, in Kondapur": what was saved, said back once. Only a short area is read out, as a long one is mostly noise."""
        if "ticket_done_about" not in self._lines:
            return ""
        where = AREA_LEAD.sub("", self._area).strip(" ,.") if self._area != "named above" else ""
        where = where if where and len(where) <= 40 and len(where.split()) <= 5 else ""
        thing = self._thing() if self._saved in ("repair", "other") else ""
        what = ", in ".join(filter(None, (f"your {thing}" if thing else "", where)))
        return fill(self._lines["ticket_done_about"], about=what) if what else ""

    def _topic_of(self, said, *story) -> str:
        """What they are talking about now; else what they told of before. Money and "repair" come up with every problem, so they count last."""
        def first(texts, topics):
            for text in texts:
                found = [(m.start(), t) for t, p in topics if (m := re.search(rf"\b(?:{p})", text, re.I))]
                if found:
                    return min(found)[1]
            return None

        strong = [x for x in TOPICS if x not in WEAK_TOPICS]
        repair = [x for x in WEAK_TOPICS if x[0] == "repair"]
        last = first(story, strong)
        if last in ("connection", "order") and not first([said], strong):
            return last  # "send a technician", about the internet
        return first([said], strong) or first([said], repair) or last or first([said, *story], WEAK_TOPICS) or "other"

    def _drop(self):
        self.need, self.guide, self._pending, self._unclear = None, None, None, False

    def again(self) -> Act | None:
        """The question that is waiting for an answer, to be asked once more."""
        return self._ask_again(self.need) if self.need and self.need is not Need.STEP else None

    def gave_up(self):
        """A number could not be captured. The caller has just been told that a person can help."""
        self._drop()

    async def _fresh(self, said) -> Act:
        if BYE.match(said) and not self.guide or GOODBYE.search(said) and "?" not in said and len(said.split()) <= 10:
            return line("goodbye", hang_up=True)
        if self._last in SAVED and WRAPS.match(said):  # "that's it?" right after the ticket: it is, and the call ends there
            return line("ticket_wrap" if "?" in said and "ticket_wrap" in self._lines else "goodbye", hang_up=True)
        if OLD_TICKET.search(said) and not NAMES_ORDER.search(said) and not self._saved and "ticket_lookup" in self._lines and not DO_IT.search(said):
            self._offer_person(said)
            return line("ticket_lookup")
        if self._saved and self._ticket and "ticket_done" in self._lines and SAYS_TICKET_NO.search(said) and not DO_IT.search(said):
            return line("ticket_done", digits=" ".join(SAY[int(d)] for d in self._ticket))  # they want the number read out again, not a new ticket
        if self._about and ABOUT.match(said):
            self._lost = 0
            return self._resume(Act(Do.TEXT, "about", text=self._about))
        for pattern, name in ((LANGUAGE, "english_only"), (WHO, "who_am_i"), (ASKS_RULES, "private_rules")):
            if name in self._lines and pattern.search(said):
                return self._resume(line(name))
        if IS_HUMAN.search(said):
            return Act(Do.LLM)
        asks = NOT_WANTED.sub(" ", said)
        wants_visit = (TICKET.search(asks) or SEND.search(asks)) and not ALREADY.match(said)
        if self._saved and "ticket_unwanted" in self._lines and (DECLINES.search(said) or REFUSAL.search(said) or re.search(r"\bno ticket\b", said, re.I)) \
                and not THANKS.match(said) and len(said.split()) <= 12:
            try:
                if await self._tool("add_to_ticket", {}, self._store.add_to_ticket, self._ticket, "the caller does not want this ticket"):
                    self._declined = True
                    return line("ticket_unwanted")
            except Unavailable:
                pass
        if self._saved and "ticket_next" in self._lines and not CALLBACK.search(said) and not PERSON.search(said) and (
                AFTER.search(said) or NOTED.search(said) or IS_DONE.search(said) or wants_visit) and self._topic_of(said) in (self._saved, "other") and not self._approved.answer(said):
            name = "ticket_noted" if NOTED.search(said) else "ticket_not_yet" if IS_DONE.search(said) else "ticket_next"
            return line(name if name in self._lines else "ticket_next")
        if wants_visit and "?" in said and not re.search(r"\bbook\b|\bcancel\b", said, re.I) and (found := self._approved.answer(said)):  # "I want a new connection, what is the price?"
            self._hinted = "person"  # "yes, send him" may follow
            return self._resume(Act(Do.TEXT, f"answer:{found.id}", text=found.say))
        if CALLBACK.search(asks):
            return self._ask_callback(said)
        if PERSON.search(asks) or LEGAL.search(said) or PAYMENT.search(said):
            return self._offer_person(said)
        if (STATUS.search(said) and MINE.search(said) or ONLY_ORDER.match(said)) and self._orders:
            return await self._status()  # with no order to look up the turn goes on: an approved answer, then the LLM and a ticket
        if wants_visit or CANCEL.search(said) and not CANCEL_ASKS.search(said):
            return self._ask_ticket(said)
        if act := self._requested(said):
            return act
        if UPSET.search(said):
            return self._offer_person(said)
        if (m := LISTENING.search(said)) and len(said[m.end() :].split()) >= 3 and ASKS.search(said[m.end() :]):
            said = said[m.end() :].strip(" ,.")  # "I have one question, what are your timings": the question is what counts
        if self._saved and self._vague_area(said) and "ticket_added" in self._lines and "?" not in said:
            try:  # "it is in Madurai, Anna Nagar", after only a temple was named
                if await self._tool("add_to_ticket", {}, self._store.add_to_ticket, self._ticket, f"area: {place(said)}"):
                    self._area = place(said)
                    return line("ticket_added")
            except Unavailable:
                pass
        if (found := self._approved.answer(said)) and not self._other_type(said, found):
            self._lost = 0
            return self._resume(Act(Do.TEXT, f"answer:{found.id}", text=found.say))
        if (self._approved.near_miss(said) or self._other_type(said)) and "unknown_offer" in self._lines and not self.guide and not self._saved and not self._declined:
            self._ask_ticket(said)
            return line("unknown_offer")  # the LLM would be tempted by the near answer (LIVE: 600 rupees for a central plant)
        if REFUND.search(said) and "refund_offer" in self._lines and not self._saved and not self._declined and not ASKS.match(said):
            return self._offer_person(said)
        if not self.guide and (guide := self._approved.guide(said)):
            return self._start(guide)
        return await self._search(said)

    def _requested(self, said) -> Act | None:
        """What the trained model hears as a request, where no fixed rule did. It only leads to a question, like every request."""
        name = self._approved.request(said)
        if name == "cancel_visit":
            return self._ask_cancel(said)
        if name in ("book_visit", "move_visit", "cancel_visit", "visit_status"):
            return self._ask_ticket(said)
        if name == "callback":
            return self._ask_callback(said)
        return self._offer_person(said) if name in ("complaint", "charged_wrong", "wants_person") else None

    # --- knowledge
    async def _search(self, said) -> Act:
        words = terms(said)
        self.passages = ()
        if not words or CHAT.match(said) and len(words) <= 2:
            return Act(Do.LLM)
        if self._saved and "ticket_next" in self._lines and len(said.split()) <= 5 and (answer(said) or TAKES_UP.search(said)):
            return line("ticket_next")
        if self._saved and "ticket_added" in self._lines and "?" not in said and not ASKS.search(said) and not THANKS.match(said) and len(said.split()) >= 3 and (
                ADDS.search(said) or self._told_of_ticket and TIMES.search(said)):  # nothing else they say is added unasked
            try:  # "morning time only, I have office after that"
                if await self._tool("add_to_ticket", {}, self._store.add_to_ticket, self._ticket, said):
                    return line("ticket_added")
            except Unavailable:
                pass
        try:
            rows = await self._tool("search_knowledge_base", {"words": words}, self._store.candidates, words)
            if self._weights is None:
                texts = await self._tool("search_knowledge_base", {}, self._store.all_text)
                self._weights = Weights([*texts, *self._facts.splitlines()])
        except Unavailable:
            rows, self._weights = [], self._weights or Weights(self._facts.splitlines())
        good, in_facts = find_passages(self._weights, said, rows, self._facts.splitlines())
        self.passages = tuple([*self._approved.likely(said), *(f"{r.section}: {r.text}" if r.section else r.text for r in good)][:3])
        if not self.passages and not in_facts and "listening" in self._lines and LISTENING.search(said) and len(said.split()) <= 14:
            return self._resume(line("listening"))  # they have not asked yet
        if not self.passages and not in_facts and (TALK.search(said) or not ASKS.search(said)):
            return Act(Do.LLM)
        if not self.passages and not in_facts:
            self._lost += 1
            if self.guide or "unknown_offer" not in self._lines or not (len(self._story) > 1 or any(self._weights.knows(w) for w in words)):
                return self._resume(line("not_known"))  # also for what has nothing to do with the business
            if self._lost == 1 or self._saved or self._declined:  # it may be in the facts in other words. No second ticket, and none after a no
                return Act(Do.LLM)
            if self._lost % 3 == 1:
                return self._offer_person(said)
            self._ask_ticket(said)  # never a dead end: a person can answer it
            return line("unknown_offer" if self._lost % 3 == 2 else "unknown_offer_again")
        self._lost = 0
        return Act(Do.LLM, passages=self.passages)

    def check(self, said: str) -> str | None:
        """Before a piece of an LLM reply is spoken: the line to say instead, if it holds a made-up figure or a false claim."""
        words = re.findall(r"[a-z0-9']+", said.lower())
        if self._private and any(tuple(words[i : i + 6]) in self._private for i in range(len(words) - 5)):
            return "private_rules" if "private_rules" in self._lines else "nothing_done"
        if claims_action(said):
            if (HINT.search(said) or SEES.search(said)) and "unknown_offer_again" in self._lines and not self._saved:  # "I can arrange a technician": make it a true offer
                self._ask_ticket(self._story[-1] if self._story else "")
                return "unknown_offer_again"
            return "nothing_done"
        if "?" in said and re.search(r"\b(?:raise|raised|open|create|register)\b", said, re.I) and re.search(r"\bticket\b", said, re.I):
            self._hinted = "ticket"
        elif "?" in said and not re.search(r"\b(?:technician|engineer|mechanic|ticket|person|team|someone|arrange\w*|schedul\w*|book\w*|call you)\b", said, re.I):
            self._hinted = ""  # it asked about something else, and a yes is a yes to that: "shall I tell you the address?"
        elif HINT.search(said):
            self._hinted = self._hinted or "person"
        # What the caller claimed is no source: "my friend said I get 50 percent off". It may only be repeated as theirs.
        passed = r"\byou(?:'ve| have) (?:already )?(?:waited|been waiting|been without)\b|\b(?:is|was) (?:such )?a (?:very )?long (?:time|wait)\b"  # only time already gone
        waited = re.search(passed, said, re.I) and not re.search(r"\b(?:will|'ll|take|takes|taking|within|needs?|comes?|arrives?|only|usually)\b", said, re.I)
        theirs = self._sources[-12:] if waited or re.search(r"\byou (?:said|say|told|mentioned|asked)\b", said, re.I) else ()
        bad = invented(said, *self.passages, *theirs, *self._told, self._facts, approved=self._approved.says)
        return "not_known" if bad - echoed(said, bad, *self._sources[1:][-2:]) else None  # [0] is the fact sheet, not the caller

    # --- guides
    def _start(self, guide: Guide) -> Act:
        if guide.id in self._guided:
            return self._ask_ticket(self._story[-1] if self._story else guide.id)
        self._guided.add(guide.id)
        self.guide, self.need, self._unclear = GuideRun(guide), Need.STEP, False
        return self._step()

    def _step(self) -> Act:
        self.need = Need.STEP
        return Act(Do.TEXT, f"step:{self.guide.guide.id}:{self.guide.at}", text=f"{self.guide.step.say} {self.guide.step.check}")

    def _step_again(self) -> Act:
        return replace(self._step(), before="guide_repeat" if "guide_repeat" in self._lines else "")

    def _resume(self, act: Act) -> Act:
        """A question in the middle of a guide was answered; the guide waits at the same step."""
        if self.guide:
            self.need = Need.STEP
        return act

    async def _guide_says(self, said) -> Act | None:
        run, what = self.guide, reads(said, self.guide.step.check)
        if any(p.search(said) for p in (PERSON, LEGAL, TICKET, SEND, CALLBACK, PAYMENT, CANCEL)):
            return None  # heard before any reading of "is it working now?"
        if raises(said):  # "yes, okay, raise it", in the middle of a step
            return self._ask_ticket(said)
        if TRIED.search(said):
            if re.search(r"\b(?:all|every(?:thing)?|same thing)\b", said, re.I):  # "I did all this already"
                return self._ask_ticket(said)
            what = Heard.FAILED
        elif "steps_refused" in self._lines and REFUSES.search(said):
            self._ask_ticket(said)
            return line("steps_refused")
        elif UPSET.search(said):
            return None
        elif re.search(r"\b(?:i am|i'm|only|just) asking\b|\basking (?:about |for |the )*(?:price|rate|cost)\b", said, re.I):
            self._drop()  # "cooling is fine! I am asking price": the steps were a misunderstanding
            return None
        elif WHAT_TO_DO.search(said):
            what = Heard.REPEAT
        elif what is Heard.FIXED and (TAKES_UP.search(said) or "?" in said):
            what = Heard.UNCLEAR
        if run.step.later and "guide_later" in self._lines and (what is Heard.WAIT or what in (Heard.UNCLEAR, Heard.FIXED, Heard.OTHER) and WILL_TRY.search(
                said) and "?" not in said and not re.search(r"\b(?:now|already|done)\b", said, re.I)):
            self._drop()  # it takes an hour: they try it after the call
            return line("guide_later")
        if NEXT.search(said) and what in (Heard.UNCLEAR, Heard.OTHER):
            return self._step() if run.go_on() else line("guide_unclear")  # "Next step." answers the step's own question neither way, and still means: go on
        if run.step.go_on:
            if NEXT.search(said):
                return self._step_again() if not done_with(said, run.step.check) else self._step() if run.go_on() else line("guide_unclear")
            if done_with(said, run.step.check):
                return self._step() if run.go_on() else line("guide_unclear")
            at_switch = re.search(r"\b(?:switch|wall|plug)\b", f"{run.step.say} {run.step.check}", re.I)
            wet = at_switch and re.search(r"\b(?:wet|water (?:is )?(?:on|in|near|around) (?:the |that )?(?:switch|plug|board))\b", said, re.I)
            if (wet or what is Heard.FAILED and "switch dry" in run.step.check.lower()) and "danger_next" in self._lines:
                self._drop()
                self.need = Need.SAFE
                return line(self._emergency.wet_switch())  # a wet switch: keep away from it
            if what is Heard.FAILED and len(said.split()) > 3 and run.unclear < 2:  # "the switch is still on. I will open the filter?"
                run.unclear += 1
                return self._step_again()
            if what is Heard.FAILED:  # "no, I can't": the rest makes no sense without it
                self._ask_ticket(said)
                return line("steps_refused") if "steps_refused" in self._lines else line("person_offer")
        if what in (Heard.FIXED, Heard.UNCLEAR) and COMES_BACK.search(said):  # "now it is working. When it rains only it goes"
            return self._ask_ticket(said)
        if what is Heard.FIXED:
            self._drop()
            return line("guide_fixed")
        if what is Heard.STOP:
            self._drop()
            return self._offer_person(said)
        if what is Heard.REPEAT:
            return self._step_again()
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
        run.unclear += 1
        if run.unclear == 2:
            return self._step_again()
        if run.unclear > 2 and "steps_refused" in self._lines:
            self._ask_ticket(said)
            return line("steps_refused")
        return line("guide_unclear")

    # --- replies to what code just asked
    async def _expected(self, said, damaged=False) -> Act | None:
        need = self.need
        if self._cancelling and need is Need.TICKET and "?" not in said and not DECLINES.search(said) and not re.search(r"\b(?:no|not|don't|wait)\b", said, re.I) and any(
                YES_CANCEL.match(p) or raises(p) for p in re.split(r"[.!]\s*", said) if p.strip()):
            said = "yes please"  # here "cancel it" is a yes, not a change of mind
        elif need in (Need.TICKET, Need.PERSON) and not self._cancelling and not damaged and CANCEL_VISIT.search(said) and "?" not in said:
            return self._ask_cancel(said)  # "repair nahi, cancel. Today's visit, I don't want it"
        if need is Need.SAFE:
            return None  # they said goodbye
        if need is Need.STEP:
            return await self._guide_says(said)
        if need is Need.TICKET_PHONE:
            return await self._no_phone_yet(said, damaged)
        raised = need is Need.TICKET and raises(said)
        if need in (*WRITES, Need.PERSON) and not raised and GOODBYE.search(said) and refuses(said) or need in WRITES and re.match(r"\W*not now\b.*\bbye\W*$", said, re.I):
            self._drop()
            return line("goodbye", hang_up=True)  # "not now, thank you. Bye."
        if need in (*WRITES, Need.PERSON, Need.WINDOW, Need.TICKET_ABOUT) and not raised and not damaged and (
                DECLINES.search(said) and not re.search(r"[.!?]\s+\S.*(?:\?|\btell me\b)", said) or REFUSAL.search(said) and not (
                    len(said.split()) > 6 and ASKS.search(said))):
            return self._dropped()
        if need in (Need.PERSON, Need.CALLBACK) and not damaged and "?" not in said and not CALLBACK.search(said) and (TICKET.search(said) or raises(said)):
            asked = self._ask_ticket(said)  # "fine, raise your ticket" names the ticket, not the call back that was offered
            if not raises(said):
                return asked  # "send a technician" asks for a visit, and the ticket for it is still offered, not assumed
            self._agreed = True  # a whole request of its own needs no second yes: it would be the same question twice
            return self._next_for_ticket() or await self._write()
        if need is Need.TICKET_ABOUT:
            if answer(said) is False or BYE.match(said) or GOODBYE.search(said):
                return self._dropped()
            if damaged:
                return self._ask_again(need)
            self._story = [said]
            self._topic = self._topic_of(said)
            return self._next_for_ticket() or await self._write()
        if need is Need.TICKET_AREA:
            if damaged:
                return self._ask_again(need)
            if refuses(said) or BYE.match(said) or GOODBYE.search(said):
                return self._dropped()
            self._area = place(said)
            return self._next_for_ticket() or await self._with_or_without_number()
        if need in (Need.ORDER, Need.PHONE) and "no_order_number" in self._lines and NO_NUMBER.search(said):
            self._ask_ticket(said)
            self._topic, self._looking = "order", True
            return line("no_order_number")
        yes = answer(said)
        words = re.findall(r"[a-z']+", said.lower())
        if need in (*WRITES, Need.PERSON):
            if clear_yes(said) or raised:
                yes = True  # "yes, call me, I want it before Thursday", "okay leave it, just raise it"
            elif yes:
                yes = None  # "okay", "right", "ok thank you": said while listening, too. Nothing is saved for that
        elif yes is None and words and "?" not in said and words[0] in ("yes", "yeah", "yep", "ya", "haan", "ok", "okay", "sure", "please", "go") and set(words) <= AGREES:
            yes = True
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
                self._declined = True
                return line("write_cancelled")
        elif need in (Need.TICKET, Need.CALLBACK, Need.AGAIN):
            topic = self._topic_of(said)
            if need is Need.TICKET and yes is None and len(words) >= 5 and topic not in ("other", "payment", self._topic) and not DECLINES.search(said):
                return self._ask_ticket(said)  # they have gone on to another problem
            asks = TICKET.search(said) or SEND.search(said) or CANCEL.search(said) or len(words) <= 9 and (TAKES_UP.search(said) or DO_IT.search(said))
            wants = need is Need.TICKET and asks and not damaged and not DECLINES.search(said)
            if yes or wants:  # "can somebody come today?" is no answer to "shall I raise a ticket", so it leads on, but saves nothing yet
                self._agreed = bool(yes)
                if need is Need.TICKET and (ask := self._next_for_ticket()):
                    return ask
                if yes:
                    return await self._write()
                self._unclear = True
                return self._ask_again(need)
            if yes is False:
                rest = re.split(r"[.,!?]\s+", said, maxsplit=1)[-1] if re.search(r"[.,!?]\s+\S", said) else ""
                if need is Need.TICKET and self._topic_of(rest.lower().partition(" for ")[2] or "") not in ("other", self._topic):
                    return self._ask_ticket(rest.partition(" for ")[2])  # "no, not payment, for the slow internet"
                self._drop()
                self._declined = True
                if rest != said and len(terms(rest)) >= 2:
                    return await self._fresh(rest)  # "no need to call. Just tell me, will you put it together?"
                return line("write_cancelled")
        elif need is Need.WINDOW:
            pick = self._picked(said)
            if pick is not None:
                self._window, self.need, self._unclear = self._windows[pick], Need.CALLBACK, False
                return line("callback_confirm", window=self._window[2])
            if TIMES.search(said) or re.search(r"\b(?:today|tomorrow)\b", said, re.I):  # "tomorrow morning"
                return self._offer_windows(said)
            if yes is False:
                self._drop()
                return line("write_cancelled")
        if need is Need.TICKET and yes is None and ASKS.search(said) and len(words) >= 5:  # another question instead of an answer
            self._drop()
            return None
        if self._is_new_request(said) or self._unclear:
            self._unsure_write = self._pending if need is Need.AGAIN else None  # it may have been saved: a new try must use the same key
            self._drop()
            return None
        self._unclear = True
        return self._ask_again(need)

    def _is_new_request(self, said) -> bool:
        return bool(BYE.match(said) or any(p.search(said) for p in (PERSON, LEGAL, PAYMENT, TICKET, CALLBACK, SEND, CANCEL)) or STATUS.search(said) and MINE.search(said)
                    or self._approved.answer(said) or self._approved.guide(said))

    def _ask_again(self, need) -> Act:
        if need is Need.TICKET_PHONE:
            return line("ticket_phone", wants=Kind.PHONE)
        if need is Need.TICKET_ABOUT:
            return line("ticket_about")
        if need is Need.TICKET_AREA:
            return line("ticket_area")
        if need is Need.SAFE:
            return line("danger_next")
        return {
            Need.ORDER: lambda: line("verify_order", wants=Kind.ORDER), Need.PHONE: lambda: line("verify_phone", wants=Kind.PHONE),
            Need.CALLBACK_PHONE: lambda: line("callback_phone", wants=Kind.PHONE), Need.PERSON: lambda: line("person_offer"),
            Need.TICKET: lambda: line("ticket_confirm", topic=self._named()), Need.TWO_FAILED: lambda: line("guide_two_failed"),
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
        return {Need.ORDER: Kind.ORDER, Need.PHONE: Kind.PHONE, Need.CALLBACK_PHONE: Kind.PHONE, Need.TICKET_PHONE: Kind.PHONE}.get(self.need)

    async def numbers(self, said: str, got: list[tuple[Kind, str | None]]) -> Act:
        """The caller's sentence, and the numbers in it as the caller confirmed them. None: could not be captured."""
        act = await self._numbers(said, got)
        self._last = act.name
        return act

    async def _numbers(self, said, got) -> Act:
        self._sources.append(said)
        if self.hears_danger(said):
            return self._danger(said)
        if self.need is Need.TICKET_PHONE:
            if self._vague_area(said):  # "Madurai, and my number is ..."
                self._area = f"{self._area}, {' '.join(m[0] for m in AREA.finditer(said))}"[:200]
            self._phone = next((n for k, n in got if k is Kind.PHONE and n), "")
            return await self._with_or_without_number()
        self._remember(counted(said))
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
        if self.need is Need.TICKET and self._looking and any(k is Kind.ORDER for k, _ in got) and self._orders:  # they have found it after all
            self._drop()
            return await self._status(given=True)
        if self.need is Need.TICKET:
            return self._ask_again(self.need)
        if self.need is Need.CALLBACK_PHONE or self.need is None and CALLBACK.search(said):
            self._words = self._words or said
            return self._offer_windows()
        if self.need is None and all(k is Kind.PHONE for k, _ in got) and not self._order and not (STATUS.search(said) and MINE.search(said)):
            if self._saved and "ticket_added" in self._lines:  # the number they did not have before
                try:
                    if await self._tool("add_to_ticket", {}, self._store.add_to_ticket, self._ticket, "", self._phone):
                        return line("ticket_added")
                except Unavailable:
                    pass
            if self._story and not CALLBACK.search(said):
                return self._ask_ticket(said)
        if (TICKET.search(said) or CANCEL.search(said)) and self.need is None:
            return self._ask_ticket(said)
        if (PERSON.search(said) or PAYMENT.search(said) or LEGAL.search(said)) and self.need is None:
            return self._offer_person(said)
        return await self._status(given=True, said=said)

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

    async def _status(self, given=False, said="") -> Act:
        """Order number and registered phone together prove who is calling (decision 52). Caller ID never does."""
        if self._order in self._verified and self._order:
            return await self._tell(self._order)
        if not self._orders:
            # Nothing to look up, so the checks can never end anywhere: asking a restaurant's caller for an order number and then for the
            # phone number registered with it costs them the whole call. A ticket reaches the team that can look.
            return self._ask_ticket(said or self._words or "")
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
        if status == "delayed" and "sorry_delay" in self._lines:
            self._offer_person("the order is delayed")
            told = line("order_status", status=self._statuses[status], day=spoken_day(date.fromisoformat(due))) if due else line(
                "order_status_no_day", status=self._statuses[status])
            return replace(told, after="sorry_delay")
        if due and status not in ("delivered", "cancelled"):
            return line("order_status", status=self._statuses[status], day=spoken_day(date.fromisoformat(due)))
        return line("order_status_no_day", status=self._statuses[status])

    # --- people, tickets and callbacks
    def _offer_person(self, said) -> Act:
        self.guide, self.need, self._words, self._unclear = None, Need.PERSON, said, False
        name = "person_direct" if PERSON.search(said) else "refund_offer" if REFUND.search(said) and not PAYMENT.search(said) else "person_offer"
        return line(name if name in self._lines else "person_offer")

    def _ask_ticket(self, said) -> Act:
        self.guide, self.need, self._words, self._unclear = None, Need.TICKET, said, False
        self._topic = self._topic_of(said, *self._story)
        self._phoneless = self._cancelling = False
        self._new_write("ticket")
        timed = TIMES.search(said) or re.search(r"\b(?:today|tomorrow|now itself|immediately)\b", said, re.I)
        if timed and (SEND.search(said) or COMING.search(said)):  # "it broke on Monday" asks for no time
            self._wish = said
        if "ticket_confirm_time" in self._lines and self._wish == said:
            return line("ticket_confirm_time", topic=self._named())  # they may think that the time is booked
        return line("ticket_confirm", topic=self._named())

    def _other_type(self, said, found=None) -> bool:
        """They named a window AC a moment ago, and the answer that fits this sentence is about split ones."""
        found = found or self._approved.answer(said)
        named = {w.lower() for s in self._story[-3:] for w in re.findall(r"\b(?:window|cassette|central|ducted|portable)\b", s, re.I)}
        return found is not None and any(w in found.unless for w in named) and not re.search(r"\b(?:not|no) (?:window|cassette|central)\b", said, re.I)

    def _vague_area(self, said) -> bool:
        """The ticket holds only a landmark, and now they name the city or street."""
        return self._area not in ("", "named above") and not AREA.search(self._area) and AREA.search(said) is not None

    def _ask_cancel(self, said) -> Act:
        """Nothing is cancelled on the call. What it may cost is said before they agree."""
        act = self._ask_ticket(said)
        # Any cancel_*_rule, not one fixed id: a restaurant calls it cancel_booking_rule, and a party's advance depends on hearing it.
        rule = next((a for a in self._approved.answers if a.id.startswith("cancel") and a.id.endswith("_rule")), None)
        if rule is None or "cancel_visit_ask" not in self._lines:
            return act
        charge = rule.say
        self._story = self._story or [said]
        self._cancelling, self._topic = True, "visit" if "visit" in self._topics else self._topic
        return Act(Do.TEXT, f"answer:{rule.id}", text=charge, after="cancel_visit_ask")

    def _dropped(self) -> Act:
        """They do not want it any more. Nothing was saved, and none is offered again unasked."""
        self._drop()
        self._declined, self._wish = True, ""
        return line("write_dropped" if "write_dropped" in self._lines else "write_cancelled")

    def _next_for_ticket(self) -> Act | None:
        """What is still missing. Nobody can act on one without a number to call, unless the order it is about was verified."""
        if not self._story and "ticket_about" in self._lines:
            self.need, self._unclear = Need.TICKET_ABOUT, False
            return line("ticket_about")
        wants_visit = self._topic == "visit" and not self._cancelling  # to cancel one, the team needs no address
        if self._asks_area and not self._area and (wants_visit or self._topic in ("repair", "other")) and "ticket_area" in self._lines:
            if AREA.search(" ".join(self._story)):
                self._area = "named above"
            else:
                self.need, self._unclear = Need.TICKET_AREA, False
                return line("ticket_area")
        if self._phoneless or self._phone or self._order in self._verified or "ticket_phone" not in self._lines:
            return None
        self.need, self._unclear, self._no_number = Need.TICKET_PHONE, False, 0
        return line("ticket_phone", wants=Kind.PHONE)

    async def _with_or_without_number(self) -> Act:
        """A clear yes was given before: save it. Otherwise the question is asked now that everything is known."""
        if self._agreed:
            return await self._write()
        self._phoneless, self.need, self._unclear = not self._phone, Need.TICKET, False
        return self._ask_again(self.need)

    async def _no_phone_yet(self, said, damaged=False) -> Act:
        """They answered the question for a number with something else. Only "I have no number" goes on without one."""
        if damaged:
            return self._ask_again(self.need)
        if refuses(said) or BYE.match(said) or GOODBYE.search(said):  # first: "no number, cancel it"
            return self._dropped()
        if self._vague_area(said):
            self._area = f"{self._area}, {place(said)}"[:200]
            return self._ask_again(self.need)
        if self._asks_area and not self._area and AREA.search(said):  # the address, given while a number was asked for: it belongs on the ticket
            self._area = place(said)
            return self._ask_again(self.need)
        if NO_PHONE.search(said) and not re.search(r"\b(?:ticket|complaint)\b", said, re.I) and not re.search(r"\bmine\b", said, re.I):
            return await self._with_or_without_number()
        if re.search(r"\b(?:mine|my (?:own )?number|can i give|other number|another number|give you)\b", said, re.I) and self._no_number < 3:
            self._no_number += 1
            return self._ask_again(self.need)  # "her number I don't remember. Mine I can give?"
        self._no_number += 1
        wants = TICKET.search(said) or SEND.search(said) or raises(said)
        if answer(said) is False and not wants or self._no_number > 3:
            return self._dropped()
        return self._ask_again(self.need)

    @property
    def saves_without_number(self) -> bool:
        """The number could not be understood, and that is no reason to lose the ticket."""
        return self.need is Need.TICKET_PHONE

    def _ticket_saved(self, number) -> Act:
        reachable = self._phone or self._order in self._verified
        self._saved, self._ticket, self._looking, self._wish = self._topic, number, False, ""
        self._drop()
        name = "ticket_done" if reachable or "ticket_done_no_phone" not in self._lines else "ticket_done_no_phone"
        ready = next((a.say for a in self._approved.answers if a.id == "before_visit"), "") if self._saved == "repair" else ""
        about = self._saved_for() if name == "ticket_done" else ""
        return replace(line(name, digits=" ".join(SAY[int(d)] for d in number)), text=" ".join(filter(None, (about, ready))))

    def _ask_callback(self, said, keep=False) -> Act:
        self.guide, self._unclear = None, False
        if not keep:
            self._words = said
        if not self._phone:
            self.need = Need.CALLBACK_PHONE
            return line("callback_phone", wants=Kind.PHONE)
        return self._offer_windows()

    def _new_write(self, what):
        unsure, self._unsure_write, self._agreed = self._unsure_write, None, False
        if unsure and unsure[0] == what:
            self._pending = unsure
            return
        self._writes += 1
        self._pending = (what, f"{self._id}:{what}:{self._writes}")

    def _offer_windows(self, said="") -> Act:
        """said: a day or a time of day that they named."""
        free = windows(datetime.fromtimestamp(self._clock(), INDIA), self._hours, self._closed, 60)
        fits = [w for w in free if suits(said, w[0], datetime.fromtimestamp(self._clock(), INDIA))] if said else []
        first = (fits or free)[0]
        later = [w for w in (fits or free) if w[0].date() != first[0].date()] if not fits else fits[1:]
        self._windows = [first, (later or [w for w in free if w is not first])[0]]  # not both today, unless that was asked for
        self._new_write("callback")
        self.need, self._unclear = Need.WINDOW, False
        return line("callback_choice", first=self._windows[0][2], second=self._windows[1][2])

    async def _write(self) -> Act:
        """Says it is done only once the database says so. The key makes a repeat harmless."""
        if not self._agreed:  # whatever led here, nothing is saved without a clear yes
            return self._ask_again(self.need)
        what, key = self._pending
        again = self.need is Need.AGAIN
        try:
            if what == "ticket":
                order = self._order or None
                number = await self._tool("create_ticket", {"topic": self._topic}, self._store.add_ticket, key, self._topic, self._passed_on(), order,
                                          bool(order and order in self._verified), self._phone or None)
                return self._ticket_saved(number)
            start, end, spoken = self._window
            await self._tool("schedule_callback", {}, self._store.add_callback, key, self._phone, start.timestamp(), end.timestamp(), self._passed_on())
            self._drop()
            return line("callback_done", window=spoken)
        except Unavailable as e:
            slow = str(e) == "too slow"
        try:  # it may have been saved all the same
            found = await self._tool("find_write", {}, self._store.ticket if what == "ticket" else self._store.callback, key)
            if found:
                if what == "ticket":
                    return self._ticket_saved(found)
                self._drop()
                return line("callback_done", window=self._window[2])
        except Unavailable:
            slow = True
        if again:
            self._drop()
            return line("write_gave_up")
        self.need = Need.AGAIN
        return line("write_unknown" if slow else "write_failed")
