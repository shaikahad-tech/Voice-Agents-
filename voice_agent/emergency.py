"""Emergencies: which sentences tell of one, and what is said until it is over.

Fixed rules, so that nothing here depends on the LLM. The trained model may add a danger, never take one away. Every line is an approved one,
and none gives medical treatment advice. NOT reviewed by a doctor, a gas engineer or a crisis counsellor.
"""

import re

from voice_agent.numbers import REPEAT, UNITS, words_in

# Despair said quietly, with no word of dying in it. A played hospital caller said "nobody will miss me anyway" at 2 a.m. and was heard by nothing.
# "Tired" alone is never enough: only tired of living. Shared by HAZARD, so the fixed rules hear it, and by SELF, so the help is the one for a life.
_DESPAIR = (
    r"(?:nobody|no ?one) (?:will |would |is going to |gonna |really )?(?:miss|need|want)s? me|(?:nobody|no ?one) (?:will |would )?(?:even )?(?:notice|care) if i(?:'m| am| was)? gone"
    r"|(?:nobody|no ?one) is (?:there )?for me|tired of (?:living|life|this life|being alive|everything)|fed up (?:of|with) (?:my |this )?(?:life|living)"
    r"|nothing (?:is )?left for me(?! to (?:do|try|check|see|say|ask))|nothing (?:to|worth) liv(?:e|ing) for|no (?:point|meaning|purpose|use) (?:in |of |to )?(?:living|life|being alive)"
    r"|(?:my )?life (?:has|is of) no (?:meaning|point|purpose|value)|(?:better|happier) (?:off )?without me|(?:i am|i'm|becoming|become) a burden"
    r"|burden (?:on|to) (?:my |the )?(?:family|everyone|everybody|children|kids|son|daughter|wife|husband|parents|mother|father)|done with (?:this|my) life"
    r"|(?:sleep|go to sleep) and (?:not|never) wake up|(?:don't|do not|dont|never) want to wake up|(?:end|finish) (?:it all|everything)|(?:can't|cannot|cant) (?:go|carry) on any ?more"
    r"|(?:i have|i've|got) (?:nobody|no ?one|nothing) (?:left|in this world)")
_DESPAIR_LOCAL = (  # the same, in Hindi, Tamil, Telugu, Kannada, Malayalam, Bengali and Marathi written in English letters. NOT checked by native speakers
    r"mar(?:na|ne|) (?:jaana )?chaht[aiu]\w*|mar jaa?na chaht\w*|jeena nahi?n? chaht\w*|jeene (?:ka (?:mann?|mun)|ki icc?h?a) nahi?n?|mera koi nahi?n? hai"
    r"|mujhe koi yaad nahi?n? kar\w*|zindagi se (?:tang|pareshan) aa? ?gay\w*|sab khatam kar (?:dena|dun?ga)|mere bina sab (?:theek|achch?e)|thak gay[ai] hoo?n jeene se"
    r"|chanipo\w*|chaa?valani (?:undi|unnadi)|bat(?:h)?akalani le(?:du|nu)|naaku evaru leru|nannu evaru gurt\w*"
    r"|saaga (?:poren|venum)|saava (?:venum|poren)|vaazha (?:pidikkala|mudiyala)|enakku yaarum illa|yaarum (?:en|enna) nenaikka maatt\w*"
    r"|more jete chai|bachte chai na|amar keu nei|keu amake mone rakhbe na"
    r"|mara?yche ahe|jaga?ycha nahi|mala kon(?:ich|ihi) nahi|saaya?beku|badukalu ishta illa|nanage yaaru illa|marikkanam|jeevikkan thonnunnilla|enikku aarum illa")


# A laptop battery that has swollen, bulged, puffed, hissed or gone very hot. businesses/vidura.toml already guards its battery answer with these very words;
# in the fixed rules they make the kind a thing, not a "maybe", so the alarm neither loops nor ends on the caller's next question.
_BATTERY = (
    r"(?:batter(?:y|ies)|cell|power ?bank)\b[^.?!]{0,20}?\b(?:swollen|swelling|swelled|bulg\w*|puff\w*|hiss\w*|expand\w*|ballooned|phoo?l\w*|phul\w*|soo?j\w*|ubhar\w*|veeng\w*|vaap\w*)"
    r"|(?:swollen|swelling|bulging|puffed|puffy|hissing|phoo?li|phuli|soo?ji)\b[^.?!]{0,12}?\b(?:batter(?:y|ies)|cell|power ?bank)"
    r"|batter(?:y|ies)\b[^.?!]{0,20}?\b(?:very|too|really) hot")


# "Fire" is also how the engine mishears "five", so on its own it proves nothing.
HAZARD = re.compile(
    r"\b(?:smok(?:e|ing)|spark(?:s|ing)?|flames?|burn(?:ing|ed|t) (?:smell|wire|plug|socket)|(?:wire|plug|socket|switch|machine|cable|motor|battery|board|fridge|router|ac|it) (?:is |has )?(?:\w+ )?(?:burning|burnt|on fire|caught fire|melting)"
    r"|smell(?:s|ing)? (?:of |like )?(?:\w+ )?burning|(?:something|everything|house|home|kitchen|room|building|door|curtain|cloth|clothes)(?: is|'s| are)? (?:\w+ )?burning|on fire|caught fire|catch(?:ing)? fire"
    r"|(?:there is|there's|big|small|a) (?:a )?fire(?! (?:tv|stick|safety|proof|drill|exit|alarm|extinguisher|insurance|two|one|three|four|five|six|seven|eight|nine|zero))|fire (?:in|at|near|inside|from|has|broke|please|help)"
    r"|gas (?:is )?(?:\w+ )?leak(?:ing|age|s)?|leak(?:ing|age)? (?:of )?gas|smell(?:s|ing)? (?:of |like )?(?:the )?gas|gas(?: \w+)? smell|cylinder (?:is |has |was )?(?:\w+ )?leak\w*|leak\w* (?:in |from )?(?:the |my |our )?(?:gas |lpg )?cylinder"
    r"|electric(?:al)? shock|electrocut\w+|shock (?:from|of current)|(?:got|get|getting|gave|gives|giving) (?:me |him |her |us )?(?:a |an )?shocks?(?= (?:from|when (?:i|he|she|we) touch\w*)|\W*$)"
    r"|(?:getting|got|get|gets|am|was|is|been|be) (?:\w+ )?shocked (?:by|from|when|while|touching)(?! (?:\w+ ){0,2}(?:price|bill|cost|charge|charges|amount|service|quality|behaviou?r|news|response))"
    r"|short circuit\w*|(?:there is|there's|has|have|having|giving|gives|passing) (?:some |electric )?current(?= (?:in|on|from|and|when|through)|\W*$)|current (?:is )?(?:passing|leaking|leakage)"
    r"|(?:getting|got|feel|feeling) (?:the )?current (?:from|in|when)|tingl\w*|(?:fingers?|hands?|arm|leg|foot|feet) (?:\w+ ){0,3}(?:numb|buzz\w*)|(?:tickl\w*|static)(?: \w+){0,8} (?:touch\w*|machine|fridge|washer|door|tap)|(?:plug|socket|switch|wire|cable|adapt[eo]r|extension|board)(?: \w+){0,4} (?:melt\w*|discolou?red|brown|black|burnt)|(?:water|wet|leak\w*|drip\w*|rain)(?: \w+){0,4} (?:on|in|into|inside|near|over|onto|touching|through)(?: \w+){0,2} (?:switch ?board|switch|socket|plug|wires?|wiring|adapt[eo]r|extension|electric\w*|main ?board|power point)|explo(?:ded|sion|ding)|blast(?:ed)?|unconscious|not breathing|can't breathe|cannot breathe|bleeding|heart attack|faint(?:ed|ing)|passed out|(?<!table )(?<!chair )(?<!shelf )(?<!sofa )(?<!cot )(?<!bed )(?<!rack )(?<!stand )(?<!has )(?<!just )collapsed|collapsed on|(?<!table )(?<!chair )(?<!shelf )(?<!sofa )(?<!cot )(?<!bed )(?<!rack )(?<!stand )(?:has |just |has just )collapsed"
    r"|smou?lder\w*|(?:gas|burnt|burning) odou?r|copper (?:\w+ ){0,2}(?:seen|showing|visible|outside|exposed|open)|blood (?:is |was )?(?:not stopping|everywhere|coming|flowing)|(?:lot|lots) of blood|(?:cord|cable|wire|wires|insulation)(?: \w+){0,4} (?:cut open|torn|exposed|naked|bare|damaged)|(?:hand|fingers?|arm|leg|hair|child|kid|baby)(?: \w+){0,3} (?:stuck|caught|trapped|jammed)"
    r"|(?:is|got|been|was)(?: \w+)? (?:hurt|injured)(?! by the)|fell on (?:his|her|my|the)(?: \w+)? (?:head|leg|hand|foot|chest)|current (?:kott\w*|adi\w*)|neruppu|pugai|nippu|mantalu|aag lag\w*|aag (?:hai|lagi)|dhu+a+n?|current lag\w*|jal (?:raha|rahi|gaya|gayi)|gas leak ho|bachao|behosh"
    rf"|(?:kill|hurt|harm)(?:ing)? myself|suicide|(?:end|ending|take|taking) my (?:own )?life|(?:want|going) to die|(?:don't|do not|dont) (?:want to|wanna) (?:live(?! (?:in|with|at|here|there|near|on))|be alive)|no reason to live|(?:i'll|i will|want to|going to|gonna) jump (?:from|off|out of|in front)|{_DESPAIR}|{_DESPAIR_LOCAL}|{_BATTERY})\b", re.I)
HARMLESS = re.compile(  # the hazard word itself, in a use that is none: a colour, a house rule, a bleeding that is already over
    r"\b(?:smoke|fire) (?:detector|alarm|extinguisher|tv|stick)|\bspark plug|\bburning question"
    r"|\bflame (?:red|orange|yellow|colou?red?)\b|\bsmok(?:e|ing)(?: is| are)? (?:allowed|permitted|prohibited|banned|area|zone|room|section|ban|rules?|policy)\b"
    r"|\bbleeding (?:has |had |is )?stopped\b(?![^.?!]*\b(?:again|but|still|restart\w*|more|now)\b)", re.I)
NEGATES = re.compile(r"\b(?:no|not|without|never|isn't|wasn't|don't see|not any)(?: (?:any|a|the|see|like|more|sign of|signs of))*\W*$", re.I)


FIGURE = re.compile(  # words of danger that mean none. Only whole, unmistakable phrases: "smoke and sparks", "he is on fire" and "the lamp caught fire" are real
    r"\b(?:mouth|tongue) is on fire\b|\b(?:son|daughter|team|batsman|bowler|player|boy|girl|guy|fellow|staff|technician|mechanic|engineer|worker|he|she|they) (?:is|are|was|were) on fire "
    r"(?=(?:this season|in (?:the|this) (?:match|game|tournament|series))"
    r"|(?:yesterday|last (?:night|week|month|time)|that day|the other day)\b[^.?!]*\b(?:nice\w*|so well|very well|(?:good|great|best) (?:job|work)|excellent|superb|perfect|brilliant|fantastic|amazing|wonderful)\b)"
    r"|\b(?:property|stock|share|gold) market (?:is|was) on fire\b|\blike (?:a )?house on fire\b|\bexplosion of (?:egos?|colou?rs?|flavou?rs?|taste|emotions?|joy|laughter)\b"
    r"|\b(?:prices?|costs?|rates?|bills?)(?: (?:have|has|had|just|really|totally)){0,2} explod\w+|\b(?:incense|agarbatti|camphor)(?: sticks?)? (?:smoke|flames?)\b"
    r"|\bflame tests?\b|\b(?:having|had|have) a blast\b|\bburning hot (?:outside|today|here|weather|summer|sun)\b|\bfire ?fighting mode\b|\bon fire with (?:work|orders|calls)\b|\b(?:vanished|disappeared|gone) like smoke\b"
    r"|\bagni natch\w*|\bexploded (?:when|because) (?:he|she|they) (?:saw|heard|got)\b|\b(?:prices?|bills?|rates?|quotes?)(?: \w+){0,2} giv(?:e|es|ing) me (?:a |an )?heart attack\b|\bsmoke (?:effects?(?! (?:from|in|on|near|is|are|com\w+)\b)|and (?:shadows?|mirrors?))\b"
    r"|\b(?:nearly|almost) (?:fainted|collapsed|died|had a heart attack) (?:at|seeing|hearing|when i (?:saw|heard)) (?:\w+ ){0,4}(?:price|quote|bill|cost|amount|rate|charge)s?\b"
    r"|\b(?:going to |gonna |will )?die without (?:the |an? |my )?(?:ac|a c|air conditioner|fan|fridge|cooler|cooling)\b|\bdeadline (?:\w+ ){0,4}giv(?:e|es|ing) me (?:a |an )?heart attack\b"
    r"|\bbleeding (?:(?:us|me) dry|money|water|my (?:pension|savings?|salary|wallet|pocket))\b|\b(?:at|on|in|running) full blast\b|\bfire scene\b|\bsmoking (?:good|hot) (?:deal|offer|price)\b"
    r"|\bsmoke gr[ea]y\b|\bblast through (?:\w+ ){0,3}ice\b|\b(?:price|bill|quote|cost|amount) (?:(?:is|was|gave|me|us|a|real|big) ){0,4}shock\w*"
    r"|\bshock\w* (?:at|by|to see|to hear) (?:the |your )?(?:price|bill|quote|cost|amount|news)"
    r"|\b(?:was|were|been|is|are|stayed?|kept|put) (?:fully |completely |safely )?unconscious (?:during|for|under|throughout|in) (?:the |his |her |my )?(?:surgery|operation|procedure|anaesthesia|anesthesia|sedation|an(?:a)?esthetic|operation theatre|ot)\b", re.I)
_SOMEONE = (r"(?:he|she|father|mother|dad|mom|mum|mummy|amma|appa|papa|nana|nani|dadi|dada|thatha|paati|grandfather|grandmother|grandpa|grandma|husband|wife|son|daughter|brother|sister|uncle|aunty|auntie"
            r"|child|kid|baby|boy|girl|man|woman|lady|friend|maid|neighbou?r|technician|worker|someone|somebody|person)")
DOWN = re.compile(  # someone has collapsed. Never about a machine, and not about someone who does not answer a phone or gets up late
    rf"\b{_SOMEONE}(?:'s| is| was| has| are)?(?: \w+)?(?:n't| not| never| no longer)(?: \w+)? (?:get(?:ting)? up|wak(?:e|ing)(?: up)?|mov(?:e|ing)|breath(?:e|ing)|respond(?:ing)?|open(?:ing)? (?:(?:his|her|the) )?eyes)\b"
    r"(?! (?:early|on time|before|in the morning|a word|now (?:he|she) is sleeping|the|my|it|to|house|from|that|this|out|away|into|calls?|messages?|on (?:whatsapp|phone)))"
    rf"|\b{_SOMEONE}\b(?=.*\b(?:fell|falling|fallen|on the (?:floor|ground)|touched)\b)(?:(?! (?:it|ac|machine|display|remote|button|fridge|washer|switch) (?:is|was)\b).)*?"
    r"\b(?:not|n't) (?:talking|answering|responding|speaking|moving|getting up|opening (?:(?:his|her|the) )?eyes)\b"
    rf"|\b{_SOMEONE}(?:'s| is| was| has| just| suddenly| got| fell){{0,3}} (?:collapsed|unconscious|fainted|electrocuted)\b|\b{_SOMEONE}(?: is| was|'s) (?:not |hardly |barely )breathing\b(?! a word)", re.I)
SELF = re.compile(  # about their own life: nothing about machines, only the help
    rf"\b(?:suicide|(?:kill|hurt|harm)(?:ing)? myself|(?:end|ending|take|taking) my (?:own )?life|want to die|going to die|(?:live|be alive) any ?more|(?:no reason|nothing left|(?:don\'t|do not|dont|not) (?:want|wanna))(?: \w+)? (?:live|be alive|be here any ?more)|jump|{_DESPAIR}|{_DESPAIR_LOCAL})\b", re.I)
LOCAL = re.compile(  # smoke, fire, a burnt smell, a shock, fainted: in Hindi, Tamil, Telugu, Kannada, Malayalam, Bengali and Marathi. Not checked by native speakers
    r"\b(?:poga(?:lu)?|pogai|pugai|pukai|puka varu\w*|dhoo?r (?:yeto\w*|yet|nigh\w*|aala)|dh+n?o+[wy]?an?|dhua|dhuan|dhuaan|hoge (?:bar\w*|bandu|bant\w*)|benki|agni|agun|neruppu|nippu|mantalu|(?:thee|tee|thi) (?:pidi\w*|patti\w*)"
    r"|aag (?:lag\w*|hai|lagi)|behosh\w*|besudh|beshuddh?a?|hosh (?:nahi|nahin|kho\w*|gaya)|bodham (?:kettu|illa\w*|poy\w*)|mayakkam|mayangi\w*|(?:o|a)ggy?an|spruha (?:tapp\w*|led\w*)|pra[gj]n[ey]a? tapp\w*|saans nahi\w*|moochu (?:vara\w*|illa\w*))\b"
    r"|\bcurrent (?:kott\w*|adi(?:chu|chi|kk?\w*|ch\w*)?|lag(?:a|i|e|ta|la|li|gaya|gayi)?|leg(?:e|ech\w*)|hod(?:i|e|ey|it\w*|ed\w*)|bas(?:la|ala|to|taoy)|mar(?:a|la|to|ta)|shock\w*)\b"
    r"|\b(?:suttu|sutta|suda|karug\w*|karuk\w*|karinj\w*|kaal\w*|kalina|pora|poda|jalne|jalaly\w*|jalnya\w*)(?: \w+){0,2} (?:v[ao]a?s\w*|smell|gandh\w*|gondho|badbu|boo|naatram|manam)\b", re.I)


HURT = re.compile(  # a person, not a machine
    r"\b(?:collaps\w*|unconscious|faint\w*|bleed\w*|breath\w*|heart|die|died|dying|suicide|kill|live anymore|jump|hurt|injur\w*|electrocut\w*|dizzy|chest|burnt? (?:his|her|my|the) "
    r"(?:hand|finger|face|leg)|not (?:talking|answering|moving|responding|waking))\b", re.I)
THING = re.compile(  # what must not be touched. A battery only in that shape, so "the child swallowed the battery" stays a person
    rf"\b(?:{_BATTERY})|"
    r"\b(?:fire|flames?|smok\w*|spark\w*|gas|smell\w*|burn\w*|shock\w*|current|plugs?|sockets?|switch\w*|wires?|wiring|board|adapt[eo]r|melt\w*|tingl\w*|tickl\w*|static|numb|machine|fridge|refrigerator"
    r"|ac|a c|washer|cylinder|explo\w*|blast\w*)\b", re.I)
DENIES = re.compile(r"\bno (?:smoke|fire|shock|sparks?|burning|smell|danger|current|gas)\b|\b(?:just|only) (?:water|noise|ice)\b|\bnothing (?:is )?(?:burning|dangerous)\b", re.I)  # to a danger
GAS = re.compile(r"\b(?:cooking gas|lpg|cylinder)\b|\b(?:smell\w*|odou?r) (?:of |like )?(?:the )?gas\b|\bgas (?:is )?(?:smell|odou?r|leak)\w*", re.I)
MACHINE_GAS = re.compile(r"\b(?:ac|a c|air conditioner|fridge|refrigerator|compressor)(?:'s)? gas\b|\bgas (?:filling|refill\w*|charge|charging)\b", re.I)  # the one we fill, not the one that burns
STUCK = re.compile(
    r"\b(?:hands?|fingers?|arm|leg|foot|hair|head)\b[^.?!]{0,30}\b(?:stuck|caught|trapped|jammed|not coming out)\b(?! (?:in|with) (?:the |my )?(?:work|office|traffic|meeting))"
    r"|\b(?:hands?|fingers?|arm|hair|head) (?:is |are )?(?:\w+ )?inside the (?:\w+ )?(?:machine|drum|washer)\b[^?]*\bnot coming\b", re.I)
OUT = re.compile(r"\b(?:came out|is out|got (?:it|him|her) out|is free|pulled (?:it|him|her) out|not stuck)\b", re.I)
INSIDE = re.compile(rf"\b(?:{_SOMEONE}|people|children|kids|they)(?: (?:is|are|still|there)){{0,3}} inside\b(?! the (?:machine|drum|fridge))|\binside the (?:house|room|kitchen|flat)\b", re.I)
MEANS_THING = re.compile(r"\b(?:tablets?|pills?|poison|rope|knife|blade|(?:railway|train) tracks?|(?:on|from) the (?:terrace|roof|bridge))\b", re.I)
MEANS = re.compile(  # someone at risk of ending their life: not safe, or something at hand
    r"\b(?:not safe|terrace|bridge|(?:in|with) my hand)\b|^\W*(?:no|nahi|i don't know|don't know|not sure)\b", re.I)
ALONE = re.compile(r"\b(?:you are|you're|only|just) (?:only |just )?(?:a |an )?(?:machine|robot|computer|ai|bot)\b|\b(?:nobody|no one)(?: \w+){0,2} (?:listens?|cares?|there|understands?)\b|\b(?:don't|do not) care\b", re.I)
SAFE_NOW = re.compile(  # the person is all right
    rf"\b(?:{_SOMEONE}|i|we|they|everyone|everybody|all)(?:'s|'m|'re| is| am| are| has| have)?(?: \w+)? (?:ok|okay|fine|awake|better|all ?right|safe|talking|breathing|sitting up|got up|woke up|woken up)\b", re.I)
HELP_CAME = re.compile(
    r"\b(?:ambulance|(?:fire|gas) (?:people|men|man|service|engine|brigade|team|company)|doctor|police|help)(?: (?:people|men|man|service|engine|brigade|team|has|have|is|are|just|already|also)){0,3} (?:came|come|here|arrived|reached)\b", re.I)
NOT_NEWS = re.compile(  # beside it, that is no good news: "everyone is safe except my father", "he was okay in the morning", "is he fine", "help has come late"
    r"^\W*(?:is|are|will|can|has|when|if)\b|\b(?:not|no|never|\w+n't|except|but|was|were|late|if|when|until|till|before|earlier|yesterday|morning|think|maybe|hope|other|others|soon|will"
    r"|saying|says|said|told|tells)\b", re.I)
BAD = re.compile(
    r"\b(?:not|n't|isn't|doesn't|no longer) (?:\w+ )?(?:breath\w*|answer\w*|talk\w*|mov\w*|respond\w*|wak\w*|getting up|get up|open\w*|okay|ok|fine|safe|awake)\b|\b(?:unconscious|collaps\w*|faint\w*|bleed\w*|blood|dying"
    r"|on the (?:floor|ground)|fell|scream\w*|except|still (?:like that|stuck|inside|there|the same))\b", re.I)
FADING = re.compile(  # life itself: comes before everything else
    r"\b(?:not|n't|stopped|hardly|barely) (?:\w+ )?breath\w*|\bbreathing (?:is )?(?:very )?(?:slow\w*|badly|with difficulty)|\bunconscious\b|\bdying\b|\bno pulse\b|\b(?:turning|turned|lips) blue\b", re.I)
CORRECTS = re.compile(  # it was never an emergency, or it is over
    r"\b(?:did not|didn't|has not|hasn't|never) (?:collapsed?|faint(?:ed)?|fall|fallen|die|died)\b|\bi (?:meant|mean) the (?!person|man|woman)\w+|\bit(?: is|'s) (?:all )?over(?: now)?\b|\bfalse alarm\b|\b(?:by|a|my) mistake\b"
    r"|\b(?:just|only|i am|i'm|was|were) (?:just |only )?(?:kidding|joking)\b|\b(?:it was|it is|just|only) (?:just |only )?a joke\b|\b(?:only|just) asking\b|\bnot an? emergency\b|\bno emergency\b", re.I)
NOBODY = re.compile(r"\b(?:nobody|no one) (?:is |was |got )?(?:hurt|injured)\b", re.I)
YES = re.compile(r"^\W*(?:(?:oh|oh god|ok|okay|sir|madam)\W+)*(?:yes|yeah|yep|haan|han|ha)\b", re.I)
SAFE_WORDS = set(  # all that may stand beside a yes. An allowlist: "yes, all are hurt" and "yes, all the tablets" are no yes
    "yes yeah yep haan han ha sir madam please thank you thanks god oh ok okay he she is they are i am i'm he's she's we we're they're now it all everyone everybody both safe fine awake "
    "talking better came right alright outside away with me my his him her us and here sitting standing fully very mother father mom dad amma appa papa mummy wife husband "
    "son daughter brother sister baby child kids children family home".split())
UNSURE = re.compile(r"\b(?:not|no|never|\w+n't|wait|but|except|still|missing|all the|getting|bigger|worse|pain\w*|cut|near it|went back|burn\w*|closed|caught)\b", re.I)
NOT_PICKING = re.compile(r"\b(?:nobody|no one|not|isn't|don't|won't)(?: \w+){0,2} (?:pick\w*|answer\w* the (?:phone|call)|connect\w*)\b|\b(?:nobody|no one)(?: \w+){0,2} lift\w*\b|\b(?:the helpline|line|number|112|ambulance)(?: \w+){0,2} (?:busy|ringing|not (?:reachable|connecting|picking))\b", re.I)
SOMEONE_NEAR = re.compile(  # says or asks outright that they call somebody. "I want to go to my father in heaven" must never hear "yes, please do"
    rf"\b(?:(?:should|can|shall|may) i|i will|i'll|i am going to|i'm going to) (?:please |now |also )?call (?:up )?(?:my |a |the )?(?:{_SOMEONE}|friend|her|him)(?: now| up| then| please)*\W*(?:$|[.?!])", re.I)
BESIDE_YES = re.compile(  # what may be said beside a yes, whole
    r"\b(?:the )?(?:ambulance|doctor|help|(?:fire|gas) people)(?: (?:also|people|is|has|have|already)){0,3} (?:come|came|here)\b|\b(?:we|we all|all of us) (?:came|are|got) out(?:side)?\b"
    r"|\b(?:only |just )?send (?:an? |the |some |your )?(?:ac |a c )?(?:mechanic|technician|someone|somebody)\b|\bunder the fan\b|\bi(?:'ll| will) call you (?:later|back)\b", re.I)
AWAY = re.compile(r"\b(?:safe|outside|fine|away|switched (?:it )?off)\b", re.I)
HELPLINES = re.compile(r"\b(?:one one two|1 ?1 ?2|one four four one six|1 ?4 ?4 ?1 ?6|one nine zero six|1 ?9 ?0 ?6)\b", re.I)


def danger(said: str) -> bool:
    """Someone may be in danger. Only a "no" right before the hazard itself takes it back: "no power and smoke is coming" is a danger."""
    said = NOBODY.sub(" ", FIGURE.sub(" ", said))  # "nobody is hurt" is the caller's own reassurance, as it already is in _hears and says_yes
    return DOWN.search(said) is not None or STUCK.search(said) is not None or SWALLOWED.search(FIGURE.sub(" ", said)) is not None or ALLERGY.search(said) is not None or FLOOD.search(said) is not None or LOCAL.search(said) is not None or any(not HARMLESS.match(said[m.start() :]) and not NEGATES.search(said[: m.start()]) for m in HAZARD.finditer(said))


SWALLOWED = re.compile(
    r"\bswallow(?:ed|ing)\b(?! (?:my|the|his|her|a) (?:pride|money|coins?|card))|\b(?:is|are|was|keeps?) choking\b(?! (?:on|at) (?:the |your |this )?(?:bill|price|cost))"
    r"|\b(?:ate|drank|put|has|got) (?:the |a |some )?(?:\w+ )?(?:battery|detergent|bleach|coolant|poison|screw)\b[^.?!]{0,20}\b(?:mouth|throat|stomach)\b", re.I)


ALLERGY = re.compile(  # a reaction after eating: swelling of the lips, face or tongue, a throat closing, hives. A person is hurt, so the caller stays beside them
    r"\banaphyla\w*|\ballerg\w* (?:reaction|attack|shock)\b"
    r"|\b(?:lips?|face|tongue|throat|eyes?|mouth|cheeks?|eyelids?) (?:is |are |has |have |had |started |getting |all )*(?:\w+ )?(?:swell\w*|swollen)|\b(?:swell\w*|swollen) (?:of|in|on|up) (?:his|her|my|the|their) (?:lips?|face|tongue|throat|eyes?|mouth)"
    r"|\bthroat (?:is |feels |has |felt |started |getting )*(?:\w+ )?(?:clos\w*|tight\w*|block\w*|swollen|choked)|\b(?:can't|cannot|cant|unable to|not able to) swallow\b(?! properly)(?![^.?!]*\b(?:sore|cold|cough|fever|tonsil\w*)\b)"
    r"|\b(?:face|lips?|tongue) (?:is |are )?(?:puff\w*|blue)\b|\bhives\b|\bwelts? (?:is |are |all )?(?:over|everywhere)\b|\b(?:broke|breaking|came|come) out in (?:a )?(?:rash|hives)\b"
    # the same in Hindi, Tamil, Telugu, Kannada, Malayalam, Bengali and Marathi written in English letters. NOT checked by native speakers
    r"|\ballergy (?:ho gay|hui|hua|vach|aay|aagi|aayi|vandh|hoyech)\w*|\b(?:hoth|oth|chehra|chehre|jeebh|jibh)\w* (?:soo?j|suj)\w*|\bgala (?:band|jakad|sookh)\w*"
    r"|\bsaans (?:phool|ruk|band)\w*|\budadu veeng\w*|\bthondai adaich\w*|\bmoochu mutt\w*|\bpedavulu (?:vaap|uub)\w*|\bgontu (?:pattes|mooyad|biguso)\w*"
    r"|\b(?:thnot|thont) phul\w*|\bgola bondho\b|\bgolay (?:atke|chaap)\w*|\bghasa (?:band|aakhad)\w*|\bgantalu (?:kattik|moochik)\w*|\btuti (?:oo?dik|oo?t)\w*|\bchundu neer\w*", re.I)


FLOOD = re.compile(  # a machine that is on, in water
    r"\b(?:fridge|refrigerator|machine|washer|ac|unit|board|sockets?|switch\w*|plugs?|wires?|extension)\b[^.?!]{0,25}\b(?:standing|sitting|lying|half|under|dipped|floating)(?: in)? (?:the )?(?:rain |flood |dirty )?water\b"
    r"|\bwater\b[^.?!]{0,30}\b(?:reached|touching|up to|near|inside|into|entered|entering|going into|on) (?:the )?(?:sockets?|switch ?board|plug\w*|extension|wiring)\b", re.I)


def without_helplines(text: str) -> str:
    """"One one two is ringing" holds no code to hide. Only the whole number alone: beside another digit it stays, and is hidden like any other."""
    def fix(m):
        beside = words_in(text[: m.start()])[-1:] + words_in(text[m.end() :])[:1]
        return m[0] if any(w in UNITS or w in REPEAT or w.isdigit() for w in beside) else "the helpline"

    return HELPLINES.sub(fix, text)


def _clauses(said: str) -> list[str]:
    return [c for c in re.findall(r"[^.!?]+[.!?]*", said) if c.strip(" .!?")]


def good_news(said: str) -> bool:
    """First hand, about now, and nothing bad after it: "She is awake, no? She is okay now" is, "he is saying she is okay" is not."""
    good = False
    for c in _clauses(said):
        if BAD.search(c):
            good = False
        elif "?" not in c and SAFE_NOW.search(c) and not NOT_NEWS.search(c):
            good = True
    return good


def says_yes(said: str, alone=False) -> bool:
    """To "are you safe?" or "is everyone safe now, with nobody hurt?". A yes, and in every sentence only words that say the same, or one of a few
    harmless phrases. alone: not even those, for someone who spoke of ending their life."""
    parts = _clauses(NOBODY.sub(" ", said))
    if re.search(r"\b(?:only|just)\b", said, re.I):
        return False  # "yes, only my wife is safe"
    if not alone:
        parts = [BESIDE_YES.sub(" ", p) for p in parts]
    words = [re.findall(r"[a-z']+", p.lower()) for p in parts]
    if "?" in "".join(parts[:1]) or any(re.match(r"\W*(?:(?:yes|ok|okay)\W+)*(?:is|are)\b", p, re.I) for p in parts):
        return False
    return any(YES.match(p) for p in parts) and all(set(w) <= SAFE_WORDS for w in words)


def all_safe(said: str) -> bool:
    """The same without a yes: "everyone is safe", "no, nobody is hurt"."""
    rest = NOBODY.sub(" ", said)
    words = set(re.findall(r"[a-z']+", rest.lower()))
    whole = rest != said or words & {"everyone", "everybody", "all", "we", "we're"} and words & {"safe", "fine", "okay", "ok", "alright"}
    return "?" not in said and not re.match(r"\W*(?:(?:yes|ok|okay)\W+)*(?:is|are)\b", said, re.I) and bool(whole) and words <= SAFE_WORDS | {"no", "nope"} and not (words & {"no", "nope"} and rest == said)


OPTIONAL_LINES = (  # lines the chooser uses only where a business's script has them, so a script without them keeps exactly today's wording
    "danger_person_only",  # the first line for a danger to a person with no machine in it: a choking child, a reaction after eating, a collapse
    "danger_check_awake",  # danger_check for someone who may not be able to talk back, a baby or a small child
)


class Emergency:
    """What to say while something is dangerous, chosen by what the caller has just said. One line at a time, never a ticket before it is over,
    and never the same sentence twice in a row.

    No sentence ends it by itself. Good news, a correction or "the ambulance came" only leads to one plain question, and only a clear yes to that
    question ends it: patterns can be fooled ("he is breathing", "the ambulance came to the wrong house"), and then it costs one more question.
    """

    def __init__(self, lines):
        self._lines = lines
        self._self_before = False
        self.reset()

    def reset(self):
        self.kinds: set[str] = set()
        self._last, self._asked, self._checked = "", False, False
        self.over = True

    def back(self, said) -> bool:
        """They said that it was a joke, and now they speak of a rope."""
        return self._self_before and MEANS_THING.search(said) is not None

    def _hears(self, said, sure):
        """sure: the rules or the trained model hear a danger in this very sentence."""
        said = NOBODY.sub(" ", said)
        if SELF.search(FIGURE.sub(" ", said)) or self.back(said):
            self.kinds.add("self")
            self._self_before = True
        if GAS.search(said) and not MACHINE_GAS.search(said):
            self.kinds.add("gas")
        if STUCK.search(said):
            self.kinds.add("stuck")
        if DOWN.search(said) or SWALLOWED.search(said) or ALLERGY.search(said) or danger(said) and HURT.search(said) or self.kinds and BAD.search(said) and re.search(rf"\b{_SOMEONE}\b", said, re.I):
            self.kinds.add("person")
        if DOWN.search(said) or FADING.search(said):
            self.kinds.discard("stuck")  # not breathing comes before a hand in the drum
            self.kinds.add("person")
        if THING.search(said):
            self.kinds.add("thing")
        if sure and (not self.kinds or HURT.search(said) and self.kinds <= {"thing"}):
            self.kinds.add("maybe")

    def _spoken(self, name, instead) -> str:
        """A line from OPTIONAL_LINES where the script has it, and the one it replaces where it does not."""
        return name if name in self._lines else instead

    def _check(self) -> str:
        """"Are they awake and responding to you now?" wherever a business has written it: a baby cannot talk back."""
        return self._spoken("danger_check_awake", "danger_check")

    def _turn(self, *names) -> str:
        at = names.index(self._last) + 1 if self._last in names else 0
        name = names[at % len(names)]
        self._last = name if name in self._lines else "danger"
        self._checked = self._checked or name == "danger_check_you"
        return self._last

    def _choose(self, said) -> str:
        k = self.kinds
        if "self" in k:
            if self._last and (MEANS.search(said) or MEANS_THING.search(said)):
                return self._turn("danger_self_now")
            if self._last and ALONE.search(said):
                return self._turn("danger_self_heard")
            return self._turn("danger_self", "danger_self_again", "danger_check_you")
        if self._last and INSIDE.search(said):
            return self._turn("danger_inside")
        if "stuck" in k:
            return self._turn("danger_stuck", "danger_stuck_again")
        again = "danger_person_again" if "thing" in k else "danger_person_stay"
        if {"gas", "person"} <= k:
            # a gas leak with someone collapsed has no wire in it either
            person = self._spoken("danger_person_only", "danger_person")
            return self._turn("danger_gas", person, "danger_gas_again", "danger_person_stay")
        if "person" in k:
            first = "danger_person" if "thing" in k else self._spoken("danger_person_only", "danger_person")  # a hurt person never opens with a wire
            if BAD.search(said) or self._last == self._check():  # no "are they awake?" to someone who has just said that he is not breathing
                return self._turn(first, again)
            return self._turn(first, again, self._check())
        if "gas" in k:
            return self._turn("danger_gas", "danger_gas_again")
        if "maybe" in k:
            return self._turn("danger", "danger_again", "danger_sure")
        return self._turn("danger", "danger_again", "danger_next")

    def start(self, said) -> str:
        self.reset()
        self.over = False
        self._hears(said, True)
        return self._choose(said)

    def wet_switch(self) -> str:
        self.reset()
        self.over, self.kinds, self._asked = False, {"thing"}, True
        return self._turn("danger_next")

    def goodbye(self) -> str | None:
        """Someone at risk is told the two numbers once more before they go."""
        if "self" in self.kinds and self._last != "danger_self_bye" and "danger_self_bye" in self._lines:
            return self._turn("danger_self_bye")
        return None

    def _ends(self) -> str:
        """After a clear yes. A machine that gave a shock is still there, and only then is a ticket offered."""
        self.over = True
        machine = "thing" in self.kinds and not self.kinds & {"self", "gas"}
        return self._turn("danger_ticket" if machine else "danger_over")

    def _sounds_over(self, said) -> bool:
        if DOWN.search(said) or FADING.search(said):
            return False
        if "gas" in self.kinds and DENIES.search(said):
            return True  # "it was my perfume, no gas"
        rest = CORRECTS.sub(" ", said)
        return rest != said or good_news(said) or HELP_CAME.search(said) is not None or NOBODY.search(said) is not None or OUT.search(said) is not None

    def next(self, said, sure: bool, new_request: bool, damaged=False) -> str | None:
        """The next line. None: it is over, and the sentence is answered like any other. damaged: part of it was lost, perhaps the bad part."""
        k = self.kinds
        rest = NOBODY.sub(" ", said)
        yes = not damaged and says_yes(said, alone="self" in k)  # every word is on the list
        if "self" in k:
            asked = self._last == "danger_check_you" or self._checked and re.search(r"\bsafe\b", said, re.I)  # "yes, safe!", also one line later
            if asked and yes:
                return self._ends()
            if SOMEONE_NEAR.search(said) and not (MEANS_THING.search(said) or BAD.search(said) or MEANS.search(said)):
                return self._turn("danger_self_someone", "danger_self_again")
            calm = self._sounds_over(said) and not (MEANS_THING.search(said) or BAD.search(said) or "not safe" in said.lower())
            return self._turn("danger_check_you") if calm and self._last != "danger_check_you" else self._choose(said)
        safe = yes or not damaged and all_safe(said)  # every word is on the list, so "sure" (it hears "hurt" in "nobody is hurt") adds nothing
        if safe and (self._last in ("danger_sure", "danger_sure_again") or self._last == "danger_next" and k == {"thing"}):
            return self._ends()
        if NOT_PICKING.search(said) and not FADING.search(said):
            self._hears(said, sure)
            return self._turn("danger_not_picking", "danger_person_stay")
        if self._last in ("danger_sure", "danger_sure_again") and YES.match(said) and not (danger(rest) if rest != said else sure) and not any(
                p.search(rest) for p in (BAD, HURT, MEANS_THING, STUCK, INSIDE, DOWN, FADING, UNSURE)):
            return self._turn("danger_sure", "danger_sure_again")  # a yes with words beside it that nobody can judge: ask once more, never back to the start
        self._hears(said, sure)
        if self._last == self._check() and yes or self._sounds_over(said) and not FADING.search(said) and self._last != "danger_sure":
            return self._turn("danger_sure")
        if k & {"person", "stuck", "self"} or INSIDE.search(said):
            return self._choose(said)
        if "gas" in k:
            return self._turn("danger_sure") if self._last == "danger_gas_again" and yes else self._choose(said)
        if not sure and not damaged and (DENIES.search(said) or "maybe" in k and new_request):
            self.over = True
            return None
        if "maybe" in k:
            return self._choose(said)
        if self._asked and not sure and self._last != "danger_sure" and (new_request or AWAY.search(said)):
            return self._turn("danger_sure")  # "I will not touch it. Then send somebody": the ticket comes after a clear yes
        if not self._asked and not sure:
            self._asked = True
            return self._turn("danger_next")
        return self._choose(said)
