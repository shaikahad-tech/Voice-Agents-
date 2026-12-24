import pytest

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
