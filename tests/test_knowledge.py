import pytest

from voice_agent import knowledge as K
from voice_agent.config import load_businesses
from voice_agent.knowledge import Answer, Approved, Guide, GuideRun, Heard, Step, another_machine, echoed, figures, invented, reads

A = Approved(
    (Answer("hours", ("what are your timings", "when are you open", "are you open on sunday"), "We are open from 8 am to 10 pm, every day."),
     Answer("plans", ("what plans do you have", "how much is the internet", "monthly plan prices"), "100 Mbps is 599 rupees a month."),
     Answer("install", ("how long does a new connection take", "is installation free"), "New connections take 3 working days, and installation is free.")),
    (Guide("no_internet", ("my internet is not working", "the wifi is down", "no internet connection", "router not working"),
           (Step("Check the light.", "Is it green?"), Step("Restart it.", "Did that help?"), Step("Push the cable in.", "Is it working now?"))),),
    "Moving to a new address costs 300 rupees.")


@pytest.mark.parametrize("said,id", [
    ("what are your timings", "hours"), ("when are you open please", "hours"), ("hello what are your opening hours", "hours"),
    ("what plans do you have", "plans"), ("is installation free", "install"),
])
def test_a_clear_match_is_served(said, id):
    assert A.answer(said).id == id


@pytest.mark.parametrize("said", [
    "when is my order coming", "what is the price of my plan", "is installation free in Mumbai for a business office", "are you not open on sunday",
    "what did you say your timings were earlier", "do you sell washing machines", "", "hello", "when are you open? how much is it?",
])
def test_anything_else_is_not(said):
    assert A.answer(said) is None


def test_a_problem_starts_its_guide():
    assert A.guide("hello my internet is not working").id == "no_internet" and A.guide("the wifi is down").id == "no_internet"
    assert A.guide("what are your timings") is None


@pytest.mark.parametrize("said,what", [
    ("yes it is working now", Heard.FIXED), ("yes", Heard.FIXED), ("no", Heard.FAILED), ("no it's still the same", Heard.FAILED),
    ("it is still not working", Heard.FAILED), ("it's not working", Heard.FAILED), ("done", Heard.UNCLEAR), ("yes I did that", Heard.UNCLEAR),
    ("okay", Heard.UNCLEAR), ("hold on let me check", Heard.WAIT), ("can you say that again", Heard.REPEAT), ("leave it", Heard.STOP),
    ("how much does a technician cost", Heard.OTHER), ("", Heard.UNCLEAR), ("I think it is working but not sure", Heard.UNCLEAR),
    ("yes I tried it but it did not help", Heard.FAILED), ("the internet is working", Heard.FIXED), ("nothing happened", Heard.FAILED),
])
def test_replies_to_a_step(said, what):
    assert reads(said) is what


def test_steps_come_once_each_and_a_person_is_offered_after_two():
    run = GuideRun(A.guides[0])
    given, offers = [run.at], []
    while (then := run.next()) != "over":
        offers.append(then)
        given.append(run.at)
    assert given == [0, 1, 2] and offers == ["step", "offer"] and run.failed == 3


@pytest.mark.parametrize("text,found", [
    ("it costs five hundred and ninety nine rupees", {"599"}), ("599 rupees", {"599"}), ("5,000 rupees", {"5000"}), ("two lakh fifty thousand", {"250000"}),
    ("open ten to seven", {"10", "7"}), ("closed on Sundays", {"sunday"}), ("visit tarangini.com", {"tarangini.com"}), ("twenty four degrees", {"24"}),
    ("monthly bill", set()), ("three to five days", {"3", "5"}), ("one thousand two hundred", {"1200"}), ("mon to sat", {"monday", "saturday"}),
])
def test_figures(text, found):
    assert figures(text) == found


def test_made_up_figures_are_caught():
    source = "100 Mbps for 599 rupees a month. Support from 8 am to 10 pm."
    assert invented("It is five hundred and ninety nine rupees a month.", source) == set()
    assert invented("It is 499 rupees, and we close at 9 pm on Sunday.", source) == {"499", "9", "sunday"}
    assert invented("One moment, a person can help.", source) == set()


def test_a_figure_counts_only_for_what_it_measures():
    source = "Repairs have a 90 day warranty. A visit costs 350 rupees."
    assert invented("A visit costs 90 rupees.", source) == {"90"} and invented("The warranty is one year.", source) == {"1"}
    assert invented("The warranty is ninety days, and a visit is three hundred and fifty rupees.", source) == set()


# From the Red Team's second attack: the figure is the business's own, but for something else.
@pytest.mark.parametrize("business,wrong,right", [
    ("kaveriya", "A visit costs Rs. 90.", "A visit costs Rs. 350, and we waive it if you go ahead with the repair."),
    ("kaveriya", "We are open until 9 pm.", "We're open from 9 am to 8 pm every day."),
    ("mithila", "Returns are accepted within 14 days.", "Your sofa should come in 10 to 14 working days."),
    ("mithila", "Returns are accepted within 7 days.", "Shipping is free over 999 rupees, otherwise it's 79 rupees."),
    ("tarangini", "300 Mbps is 599 rupees.", "The 100 Mbps plan is 599 rupees a month, and 300 Mbps is 899."),
])
def test_a_figure_moved_to_another_subject_is_stopped(business, wrong, right):
    b = load_businesses()[business]
    sources = (b.facts, *(a.say for a in b.answers))
    assert invented(wrong, *sources) and not invented(right, *sources)
    for line in [x for s in sources for x in s.splitlines()]:
        assert not invented(line, *sources), line


def test_the_business_own_answers_are_a_source():
    """A figure the business itself approved was never made up, even when the search missed the passage holding it."""
    facts = "Open 8 am to 8 pm."
    says = ("Ward visiting is from 11 am to 12 noon, and again from 5 pm to 7 pm.", "The canteen is open from 7 am to 9 pm.")
    assert invented("Visiting is 11 am to 12 noon and 5 pm to 7 pm.", facts, approved=says) == set()
    assert invented("The canteen is open from 7 am to 9 pm.", facts, approved=says) == set()
    # and the other way: a figure in no passage, no approved answer and no fact blob is still stopped
    assert invented("Visiting is from 3 pm to 4 pm.", facts, approved=says) == {"3", "4"}
    assert invented("The canteen is open from 6 am to 11 pm.", facts, approved=says) == {"6", "11"}
    assert invented("Visiting is 11 am to 12 noon.", facts) == {"11", "12"}  # without the sheet, nothing holds them


def test_the_sheet_never_speaks_against_a_figure_it_gives():
    """The sheet as a whole gives nearly every subject a figure, so it may only ever stand for one, never against one."""
    says = ("The advance is 10,000 rupees for a ward bed and 25,000 rupees for intensive care.",
            "A general ward bed is 2,000 rupees a day, twin sharing 3,500, a single room 5,500, and intensive care 9,000.")
    facts = "Outpatient clinics run 8 am to 8 pm Monday to Saturday."
    assert invented("Intensive care is 9,000 rupees a day. The advance is 25,000 rupees.", facts, approved=says) == set()
    assert invented("Physiotherapy runs 9 am to 6 pm, Monday to Saturday.", facts,
                    approved=("Physiotherapy in A block runs from 9 am to 6 pm, Monday to Saturday.",)) == set()
    # a figure the sheet does not give this subject is still stopped, however else the sheet uses it
    for business, wrong in [("kaveriya", "A visit costs Rs. 90."), ("kaveriya", "We are open until 9 pm."),
                            ("mithila", "Returns are accepted within 14 days."), ("tarangini", "300 Mbps is 599 rupees.")]:
        b = load_businesses()[business]
        mine = tuple(a.say for a in b.answers)
        assert invented(wrong, b.facts, approved=mine) and invented(wrong, b.facts, *mine, approved=mine), wrong


@pytest.mark.parametrize("business", ["anandam", "vidura", "suruchi", "kaveriya"])
def test_every_approved_answer_passes_the_guard_word_for_word(business):
    """LIVE, 30 played hospital calls: the sheet's own answers came back as "Sorry, I don't have that detail"."""
    b = load_businesses()[business]
    says = tuple(a.say for a in b.answers)
    for one in says:
        assert not invented(one, b.facts, approved=says), one


@pytest.mark.parametrize("reply,given", [
    ("I can't ask you to install AnyDesk, and we never ask for remote control, not even for ten minutes.", set()),
    ("No, the pickup is not 150 rupees.", set()),
    ("You said five hundred rupees, but a screen is 7,500 rupees.", set()),
    ("I can't give a discount, and there is no 50 percent off here.", set()),
    ("You can install it for ten minutes, that is fine.", {"10"}),  # it grants what they asked, and that is a promise
    ("Yes, you get 50 percent off on the repair.", {"50"}),
    ("It will take ten minutes, not long.", {"10"}),  # the refusal is about the wait, not about the figure
    ("Sorry, only ten minutes more.", {"10"}),
    ("I can't ask you to install AnyDesk, not even for twenty minutes.", {"20"}),  # a figure of its own, that nobody said
])
def test_the_callers_own_figure_may_be_handed_back(reply, given):
    """LIVE, a played repair-shop call: a protective refusal was dropped because it repeated the caller's "ten minutes"."""
    heard = "Should I install the AnyDesk only for ten minutes? He said five hundred rupees and 150 for pickup, with 50 percent off."
    bad = invented(reply, "A new screen costs 7,500 rupees.")
    assert bad - echoed(reply, bad, heard) == given


def test_nothing_is_handed_back_that_the_caller_never_said():
    assert echoed("I can't wait 40 minutes.", {"40"}, "Should I install the AnyDesk for ten minutes?") == set()
    assert echoed("Not even for ten minutes.", {"10"}, "") == set()


@pytest.mark.parametrize("said,what", [
    ("it is quieter now", Heard.FIXED), ("the smell has gone", Heard.FIXED), ("the leak has stopped", Heard.FIXED), ("no water is dripping now", Heard.FIXED),
    ("it is not leaking any more", Heard.FIXED), ("the ice has melted", Heard.FIXED), ("it is still leaking", Heard.FAILED), ("still noise is there", Heard.FAILED),
    ("the smell is not gone", Heard.FAILED), ("a little better but still smelling", Heard.FAILED), ("no water is coming", Heard.FAILED), ("not better", Heard.FAILED),
    ("now it is not on", Heard.FAILED), ("I am still wiping it", Heard.WAIT)])
def test_replies_about_noise_smell_water_and_ice(said, what):
    assert reads(said) is what


@pytest.mark.parametrize("said,question,what", [
    ("no water", "Is water coming into the machine now?", Heard.FAILED), ("water has stopped coming into the machine", "Is water coming into the machine now?", Heard.FAILED),
    ("there is no cold air", "Is it cooling now?", Heard.FAILED), ("no water now", "Has the leak stopped?", Heard.FIXED), ("no more dripping", "Has the dripping stopped?", Heard.FIXED),
    ("the light is on", "Is it cooling now?", Heard.UNCLEAR), ("fan is on", "Is it cooling now?", Heard.UNCLEAR), ("it's clean but smells", "Has the smell gone?", Heard.UNCLEAR),
    ("it is better but it smells", "Has the smell gone?", Heard.UNCLEAR), ("nothing", "Is it starting now?", Heard.FAILED), ("yes", "Is it cooling now?", Heard.FIXED),
    ("no water", "Did that help?", Heard.UNCLEAR)])
def test_a_reply_is_read_against_the_question(said, question, what):
    assert reads(said, question) is what


def test_another_machine_never_gets_these_steps():
    assert another_machine("there is a rotten smell from the fridge", "ac") and another_machine("how much for a fridge gas refill", "ac")
    assert not another_machine("there is a rotten smell from the a c", "ac") and not another_machine("it smells bad", "ac")
    assert not another_machine("my fridge and the washing machine both make noise", "fridge") and not another_machine("the microwave is broken", "")


# --- a caller says who they are before they ask, and that is not part of the question (decision 92's last open job)

@pytest.mark.parametrize("said,parts", [
    ("I am a home nurse, my patient needs physiotherapy. What timing is the physiotherapy department?",
     ["What timing is the physiotherapy department?"]),
    ("We are organising a blood donation camp in our colony. What time can our people come to donate at your blood bank?",
     ["What time can our people come to donate at your blood bank?"]),
    ("I am a nurse at a clinic here, I need to shift a patient to you. What is the intensive care charge per day, and how much advance has to be paid at admission?",
     ["What is the intensive care charge per day", "and how much advance has to be paid at admission?"]),
    ("Madam has sent me to ask, can I come at four o'clock to see the patient?", ["can I come at four o'clock to see the patient?"]),
    ("my fridge is not cooling since morning", []),
    ("hello", []),
])
def test_only_the_piece_that_asks_is_the_question(said, parts):
    assert K.asked(said) == parts


HOSPITAL = """Physiotherapy in A block runs from 9 am to 6 pm, Monday to Saturday, on a doctor's referral.
Ward visiting is from 11 am to 12 noon, and again from 5 pm to 7 pm, every day.
A general consultation costs 600 rupees, and a new hospital card 100 rupees.
No medical advice, opinion, diagnosis, medicine name or dose is given on this line.""".splitlines()


def test_a_passage_is_judged_against_the_piece_that_asks():
    weights, passage = K.Weights(HOSPITAL), HOSPITAL[0]
    whole = "I am a home nurse, my patient needs physiotherapy. What timing is the physiotherapy department?"
    asking = "What timing is the physiotherapy department?"
    assert K.covers(weights, whole, passage) == K._covers(weights, asking, passage) > 2 * K._covers(weights, whole, passage)  # the introduction had buried it
    for said in ("what are the physiotherapy timings", "how much does a car service cost", whole, "", "hello"):  # never below the whole turn's own score
        assert K.covers(weights, said, passage) >= K._covers(weights, said, passage)


def test_a_question_the_passage_does_not_hold_is_still_not_found():
    """SPEC 10: a weak match is "not found". Splitting the turn may not make a passage hold a question it does not hold."""
    weights, passage = K.Weights(HOSPITAL), HOSPITAL[0]
    for said in ("I am a home nurse, my patient needs physiotherapy. Which tablet should she take for the pain?",
                 "I am sitting with my father since morning. Can you tell me his sugar value?",
                 "my patient needs physiotherapy at home. Who will bear the cost of that, the insurance or me?"):
        assert K.covers(weights, said, passage) < K.FOUND


@pytest.mark.parametrize("business,said,id", [
    # a word of the caller's own introduction, which used to refuse an answer the sheet holds
    ("anandam", "I am a home nurse, my patient needs physiotherapy. What timing is the physiotherapy department?", "physiotherapy"),
    ("anandam", "We are organising a blood donation camp in our colony. What time can our people come to donate at your blood bank?", "blood_donation"),
    ("anandam", "kondapur bus depo opposite is it, which road", "address"),
    ("suruchi", "you forgot to pack the cold drink", "order_missing"),
    ("vidura", "my phone screen is also broken can you look at that or only vidura laptops", "not_supported"),
    ("vidura", "i repair laptops at home can i buy spare parts from your company directly", "sales"),
    ("kaveriya", "again same complaint came means money again ah", "warranty_claim"),
    ("kaveriya", "you fixed our washer last month if it does the same thing again do we get charged", "warranty_claim"),
    ("kaveriya", "now say your man repairs it and after some weeks the same trouble starts who bears the cost then", "warranty_claim"),
    ("kaveriya", "are the spares genuine or local market ones", "parts_original"),
    ("kaveriya", "is it sensible to repair a very old machine or do you just tell people to buy new", "old_machine"),
    ("kaveriya", "could my father exchange his old washing machine with you for a new one", "sales"),
    ("kaveriya", "my shifts keep changing how late can i change the visit time without paying", "move_visit_rule"),
    ("kaveriya", "i will bring the machine in my tempo tell me where to come", "address"),
    ("kaveriya", "you are near which bus stand where is your place", "address"),
])
def test_a_self_introduction_no_longer_refuses_the_answer(business, said, id):
    found = load_businesses()[business].approved.answer(said)
    assert found is not None and found.id == id


@pytest.mark.parametrize("business,said,id", [
    # the other question each narrowed word was written for: that answer must still not be spoken for it
    ("anandam", "does the physiotherapist come at home", "physiotherapy"),
    ("anandam", "is a physiotherapy home visit possible", "physiotherapy"),
    ("anandam", "do you take volunteers for the blood donation camp from our shop", "blood_donation"),
    ("anandam", "can i put a banner for our camp outside your gate", "blood_donation"),
    ("anandam", "do you people also do a free camp in the villages", "blood_donation"),
    ("anandam", "is there a bus from your hospital to the airport", "address"),
    ("anandam", "is the kondapur depot bus number two one nine going to your side", "address"),
    ("anandam", "which block is my patient admitted in", "blocks"),
    ("anandam", "which doctor is sitting right now in the medicine side", "departments"),
    ("anandam", "can my wife collect the report if she has lost the receipt", "report_time"),
    ("suruchi", "the food came cold in the parcel", "order_missing"),
    ("vidura", "do you give a stand by laptop while mine is in repair", "sales"),
    ("kaveriya", "the same fault came back six months later is it still free", "warranty_claim"),
    ("kaveriya", "does the ninety day warranty start again after the second repair", "warranty_claim"),
    ("kaveriya", "the fridge is fifteen years old should i repair it or would you buy it from me", "old_machine"),
    ("kaveriya", "can you check a second hand fridge before we buy it from someone", "old_machine"),
])
def test_the_other_question_each_word_marks_is_still_refused(business, said, id):
    answers = load_businesses()[business].approved
    assert (found := answers.answer(said)) is None or found.id != id
    assert not any(a.id == id and a.fits(said) for a in answers.answers)  # and it is not handed to the LLM either


def test_no_answer_of_any_business_is_ruled_out_by_its_own_words():
    """An `unless` word that catches one of the answer's own approved questions can never have meant that question."""
    known = {("vidura", "hours", "how late is the call centre open")}  # this ask line calls the support line a "call centre", and "centre" has to keep marking the service centres
    for name, b in load_businesses().items():
        for a in b.answers:
            for q in a.ask:
                assert a.fits(q) or (name, a.id, q) in known, f"{name}/{a.id}: {q!r}"


def test_a_turn_that_asks_two_things_is_not_refused_outright():
    """The nurse asks the intensive care rate and the admission advance together: each answer's "unless" word is the other's question."""
    ap = load_businesses()["anandam"].approved
    both = "I am a nurse at a clinic here, I need to shift a patient to you. What is the intensive care charge per day, and how much advance has to be paid at admission?"
    assert not ap.near_miss(both) and ap.answer(both) is None  # neither is spoken alone; the search and the LLM answer both
    for one in ("how much does physiotherapy at home cost", "is a physiotherapy home visit possible", "which block is my patient admitted in"):
        assert ap.near_miss(one)  # one question with one near answer is still refused outright


# --- the sheet lends a figure only for what it speaks about (the Acceptor's condition on decision 93's first loosening)

@pytest.mark.parametrize("business,reply,borrowed", [
    # a promise the sheet never approved, each figure borrowed from some unrelated line of the same sheet
    ("vidura", "You get 4 percent off on this repair.", "the four of our four cities"),
    ("suruchi", "You get 20 percent off for a group.", "the 20 of parking for 20 cars"),
    ("kaveriya", "You get 18 percent off.", "another line's 18"),
    ("kaveriya", "The warranty is 6 months.", "the 6 of a 3 to 6 slot"),
    ("vidura", "The screen has a 14 month warranty.", "the 14 of a 14 inch screen"),
    ("anandam", "A physiotherapy session costs 40 rupees.", "the digits of the hospital's own telephone number"),
    ("anandam", "The report is ready in 40 hours.", "the same digits"),
    ("vidura", "It will not take more than 4 days.", "decision 93: a bare duration borrowing the four of our four cities"),
    ("kaveriya", "It will not take more than 6 days.", "a bare duration borrowing another line's 6"),
    ("suruchi", "The wait is 20 minutes.", "the 20 of parking for 20 cars"),
    ("vidura", "Copying your files takes 200 minutes.", "the 200 of 200 GB of files"),
])
def test_the_sheet_lends_no_figure_to_a_subject_it_never_gave_one(business, reply, borrowed):
    b = load_businesses()[business]
    assert invented(reply, b.facts, approved=tuple(a.say for a in b.answers)), borrowed


@pytest.mark.parametrize("business,reply", [
    ("anandam", "Intensive care is 9,000 rupees a day."),  # decision 93 named this one: it must keep passing
    ("anandam", "The advance for intensive care is 25,000 rupees, and it is adjusted in the final bill."),
    ("anandam", "Ward visiting is from 11 am to 12 noon, and again from 5 pm to 7 pm."),
    ("vidura", "The repair will be done in 3 days."),
    ("kaveriya", "A visit costs Rs. 350, and we waive it if you go ahead with the repair."),
    ("suruchi", "Delivery costs 40 rupees, and it is free on an order above 800 rupees."),
])
def test_the_sheet_still_lends_a_figure_for_what_it_does_speak_about(business, reply):
    b = load_businesses()[business]
    assert not invented(reply, b.facts, approved=tuple(a.say for a in b.answers)), reply


def test_a_figure_may_not_cross_from_one_unit_to_another():
    """A 14 inch screen is no 14 month warranty, and 200 GB of files is no 200 minutes of copying."""
    sheet = ("A new screen for a 14 inch Vidura laptop costs 7,500 rupees, with labour.",
             "A centre can copy up to 200 GB of your files for 700 rupees.")
    for reply in ("The screen has a 14 month warranty.", "Copying your files takes 200 minutes."):
        assert invented(reply, *sheet, approved=sheet)
    assert not invented("A new screen for a 14 inch laptop costs 7,500 rupees.", *sheet, approved=sheet)
