import random

import pytest

from voice_agent.numbers import TAKES_BACK, Capture, Format, Kind, Say, Step, answer, counted, find, groups, guessed, spoken, wanted, without_numbers


@pytest.mark.parametrize("text,digits", [
    ("four five double seven one", "45771"), ("triple nine", "999"), ("4 5 double 7 1", "45771"), ("45-771", "45771"),
    ("nine eight four five zero, one two three four five", "9845012345"), ("eight to three", "823"), ("four for ate two", "4482"),
    ("double to eight", "228"), ("forty five seventy one", "4571"), ("four uh five um seven", "457"), ("fifteen oh six", "1506"),
])
def test_numbers_are_read_the_way_callers_say_them(text, digits):
    (h,) = find(text)
    assert h.digits == digits and not h.damaged


@pytest.mark.parametrize("text", ["I need it for my mother", "I want to go too", "I ate the tree", "I won", "to for ate", "it"])
def test_ordinary_words_are_never_digits(text):
    assert find(text) == []


def test_an_edge_word_is_left_out_not_guessed():
    assert [h.digits for h in find("change it to four four seven one")] == ["4471"]
    assert [h.digits for h in find("four four seven one for my flat")] == ["4471"]


@pytest.mark.parametrize("text,digits", [
    ("Seven nine six four eight foot", "796488"[:5] + "4"), ("It zero nine one two four", "809124"), ("four fire nine", "459"), ("to five", "25"),
    ("my order number is four five foot", "454"),
])
def test_sound_alikes_count_when_the_reply_is_all_digits_or_at_the_end(text, digits):
    (h,) = find(text)
    assert h.digits == digits


def test_a_double_with_nothing_after_it_is_damaged():
    (h,) = find("four five double")
    assert h.damaged
    assert find("eight double. three five")[0].digits == "8335"


@pytest.mark.parametrize("text,kind,digits", [
    ("My order number is four five double seven one", Kind.ORDER, "45771"),
    ("you can call me on 98450 12345", Kind.PHONE, "9845012345"),
    ("it is 98450 12345", Kind.PHONE, "9845012345"),
    ("the order is 9845012345", Kind.ORDER, "9845012345"),
    ("call me on 98450 12345", Kind.PHONE, "9845012345"),
    ("call me about my order on 98450 12345", Kind.PHONE, "9845012345"),
    ("my phone is dead and the complaint number is 45771", Kind.ORDER, "45771"),
])
def test_a_caller_giving_a_number_starts_capture(text, kind, digits):
    ((k, h),) = wanted(text)
    assert (k, h.digits) == (kind, digits)


@pytest.mark.parametrize("text", [
    "I need two for my flat", "I paid 2400 rupees", "it cost rs 5000", "my pin code is 560034", "it stopped on the 12", "I have waited 1500 days",
    "I ordered it in December 2025", "are you open from nine to five thirty", "it broke in 2024", "come at 10 30", "I ordered it on 15 12 2025", "Call me any time, nine to five thirty", "call me at 10 30", "since 2019 I am a customer",
    "between 9 30 and 10 30", "my bill was 2450 last month", "I paid 2400", "my flat number is 1204", "the card ending 4521", "my internet is not working", "two or three times",
])
def test_other_numbers_do_not(text):
    assert wanted(text) == []


@pytest.mark.parametrize("text,yes", [
    ("yes", True), ("Yes, that's right.", True), ("haan correct", True), ("ok", None), ("okay yes", True), ("is that right?", None), ("is that right", None), ("no", False), ("no that's wrong", False),
    ("that's not right", False), ("that is not correct", False), ("", None), ("hmm", None), ("what", None),
    ("I don't think that's right", False), ("that can't be right", False), ("yes that's wrong", False), ("isn't that right", False),
    ("yes, but the last digit is two", None), ("maybe that's right", None), ("I think that's right", None), ("almost correct", None),
    ("right, one more thing", None), ("yes that is right thank you", True), ("please correct it", None), ("correct that", None), ("correct that please", None), ("sir correct please", None), ("correct please", None),
    ("that is correct", True), ("the number is correct", True), ("correct sir", True), ("yes correct please", True), ("please correct the number", None), ("correct", True), ("yes correct", True), ("haan ji sahi hai", True),
])
def test_yes_and_no(text, yes):
    assert answer(text) is yes


def test_a_named_number_that_was_not_heard_properly_still_starts_capture():
    assert wanted("my order number is 45")[0][1].digits == "45"
    assert wanted("The Oder ID is one the second architecture")[0][1].digits == "1"
    assert wanted("my order number is", damaged=True) == [(Kind.ORDER, None)]
    assert wanted("my phone number is 98450", damaged=True) == [(Kind.PHONE, None)]
    assert wanted("where is my order", damaged=True) == []


@pytest.mark.parametrize("text,kind", [
    ("It is order number [removed]", Kind.ORDER), ("You can call me on [removed]", Kind.PHONE), ("My mobile number is [removed]", Kind.PHONE),
    ("The order ID is to [removed]", Kind.ORDER)])
def test_a_number_misheard_so_long_that_it_was_redacted_is_asked_for_again(text, kind):
    assert wanted(text) == [(kind, None)]


@pytest.mark.parametrize("text", ["my card number is [removed]", "aadhaar [removed]", "the otp is [removed]", "[removed]",
                                  "my order number is wrong and my card is [removed]", "order number, card [removed]"])
def test_a_real_secret_is_never_asked_for_again(text):
    assert wanted(text) == []


@pytest.mark.parametrize("text", [
    "my order number is 457712 I ordered it on 15 12 2025", "my order number is 457712 and two items are missing",
    "my order number is 457712 for 2400 rupees", "my order number is 457712 I paid 2400", "it is 457712 only", "my consumer number is 457712", "where is my order 457712", "it's 457712", "457712", "my order is 457712"])
def test_the_right_number_is_picked_out(text):
    assert [(k, h.digits) for k, h in wanted(text)] == [(Kind.ORDER, "457712")]


def test_an_order_and_a_phone_number_named_afterwards():
    got = wanted("my order number is 457712 and 98450 12345 is my phone number")
    assert [(k, h.digits) for k, h in got] == [(Kind.ORDER, "457712"), (Kind.PHONE, "9845012345")]


@pytest.mark.parametrize("reply", ["yes that's right my pin code is 560034", "yes that's right and my phone number is 98450 12345", "yes I paid 2400 rupees"])
def test_a_yes_with_another_kind_of_number_never_swaps_it_in(reply):
    c, _ = start()
    assert c.turn(reply) is Say.YES_NO and c.number == "45771"


def test_a_named_number_may_still_look_like_a_year():
    assert wanted("my order number is 2025")[0][1].digits == "2025"


@pytest.mark.parametrize("text,left", [
    ("my phone number is 98450", "my phone number is"), ("where is my order, order number four five double", "where is my order, order number"),
    ("I bought two chairs, my order number is 45", "I bought two chairs, my order number is"), ("order ID is to [removed]", "order ID is to")])
def test_unconfirmed_digits_are_taken_out(text, left):
    assert without_numbers(text).rstrip(" ,") == left


@pytest.mark.parametrize("text,digits", [  # heard by the real engine when "order" was said
    ("The Odoid is four seven four five", "4745"), ("It is odd a number double nine seven nine", "9979"),
    ("Three ID is seven double nine three", "7993"), ("Theodori ID is seven eight seven three nine seven two three", "78739723"),
])
def test_a_spelled_out_number_counts_even_when_its_name_was_misheard(text, digits):
    assert [(k, h.digits) for k, h in wanted(text)] == [(Kind.ORDER, digits)]


@pytest.mark.parametrize("text", [
    "the model number is seven three five one", "the serial number is four four one nine two", "error code one zero four two",
    "my flat number is one two zero four", "call one eight zero zero",
    "my pincode is five six zero zero three four", "my card ends in four seven one nine", "it was bought in two zero two four",
    "it costs one two zero zero rupees",
])
def test_other_spelled_out_numbers_are_not_order_numbers(text):
    assert wanted(text) == []


def test_a_spelled_out_phone_number_with_a_missing_word():
    assert wanted("You can call me four four one nine five six eight two")[0][0] is Kind.PHONE


def test_a_scrap_of_a_number_is_asked_for_again():
    assert wanted("Zero nine seven") == [(Kind.ORDER, None)]
    assert wanted("two") == [] and wanted("I want three") == []


def test_two_numbers_in_one_turn():
    got = wanted("order number 45771 and my phone number is 98450 12345")
    assert [(k, h.digits) for k, h in got] == [(Kind.ORDER, "45771"), (Kind.PHONE, "9845012345")]


def test_one_number_heard_in_pieces_is_not_taken_as_two():
    assert wanted("my order number is four five seven one, what, eight nine two three") == [(Kind.ORDER, None)]


@pytest.mark.parametrize("text", ["let me talk to a person", "skip it", "I don't remember", "never mind"])
def test_the_caller_can_always_stop(text):
    for steps in ([], ["no"], ["no", "no"]):
        c, _ = start()
        for s in steps:
            c.turn(s)
        assert c.turn(text) is Say.GAVE_UP and c.step is Step.GAVE_UP and c.number == ""


def test_speech_while_the_keypad_is_open_is_answered_once():
    c, _ = start()
    c.turn("no")
    c.turn("no")
    assert c.turn("four five") is Say.KEYPAD and c.turn("four five") is None and c.step is Step.KEYPAD


def test_formats():
    f = Format(5, 6)
    assert f.clean(Kind.PHONE, "919845012345") == f.clean(Kind.PHONE, "09845012345") == f.clean(Kind.PHONE, "9845012345") == "9845012345"
    assert f.clean(Kind.PHONE, "984501234") is None and f.clean(Kind.PHONE, "1845012345") is None
    assert f.clean(Kind.ORDER, "45771") == "45771" and f.clean(Kind.ORDER, "4577") is None


def test_grouping():
    assert groups(Kind.PHONE, "9845012345") == ["98450", "12345"]
    assert [groups(Kind.ORDER, "1234567890"[:n]) for n in (4, 5, 6, 7, 8, 10)] == [
        ["12", "34"], ["123", "45"], ["123", "456"], ["123", "45", "67"], ["123", "456", "78"], ["123", "456", "78", "90"]]
    assert spoken(Kind.ORDER, "45771") == "four five seven, seven one"


def start(text="my order number is 45771", keypad=True, fmt=None):
    ((kind, h),) = wanted(text)
    c = Capture(kind, fmt or Format(), keypad)
    return c, c.start(h)


def test_yes_confirms():
    c, say = start()
    assert say is Say.CHECK and c.number == "45771"
    assert c.turn("yes that's right") is None
    assert c.step is Step.DONE and c.number == "45771" and c.by == "voice"


def test_no_leads_to_one_spoken_retry_then_the_keypad():
    c, _ = start()
    assert c.turn("no") is Say.RETRY and c.number == ""
    assert c.turn("four five seven one two") is Say.CHECK
    assert c.turn("that's not right") is Say.KEYPAD and c.step is Step.KEYPAD
    for bad in ("", "12", "4577a", "123456789012", "45 771"):
        assert c.keys(bad) is False and c.step is Step.KEYPAD
    assert c.keys("45771") is True and c.number == "45771" and c.by == "keypad"


def test_without_a_keypad_it_gives_up_honestly():
    c, _ = start(keypad=False)
    c.turn("no")
    assert c.turn("it is written somewhere") is Say.GAVE_UP and c.step is Step.GAVE_UP and c.number == ""


@pytest.mark.parametrize("reply,then", [
    ("you said 45771 but it should be 45772", "45772"), ("it is 45772 not 45771", "45772"), ("45772 I said, 45771 is wrong", "45772")])
def test_a_different_number_is_always_a_correction(reply, then):
    c, _ = start()
    assert c.turn(reply) is Say.CHECK and c.number == then and c.step is Step.CONFIRM


def test_not_that_number_is_a_no():
    c, _ = start()
    assert c.turn("no not 45771") is Say.RETRY


def test_a_correction_is_read_back_never_just_accepted():
    c, _ = start()
    assert c.turn("no it's four five double seven two") is Say.CHECK and c.number == "45772" and c.step is Step.CONFIRM
    assert c.turn("no it's 45773") is Say.KEYPAD


def test_repeating_the_same_number_is_a_yes():
    c, _ = start()
    c.turn("four five seven seven one")
    assert c.step is Step.DONE


@pytest.mark.parametrize("reply", ["45771 is my old number", "45771 but the last digit is three", "is it correct?", "45771?", "please correct 45771", "is it 45771", "is that 45771", "did you say 45771", "I think 45771"])
def test_repeating_the_number_inside_something_else_is_not_a_yes(reply):
    c, _ = start()
    assert c.turn(reply) is Say.YES_NO and c.step is Step.CONFIRM
    assert c.turn("yes 45771 that's right") is None and c.step is Step.DONE


@pytest.mark.parametrize("reply", ["", "hmm", "what did you say"])
def test_silence_is_never_a_yes(reply):
    c, _ = start()
    assert c.turn(reply) is Say.YES_NO and c.step is Step.CONFIRM
    assert c.turn(reply) is Say.RETRY and c.number == ""


def test_a_yes_with_something_lost_is_asked_again():
    c, _ = start()
    assert c.turn("yes that's right", damaged=True) is Say.YES_NO and c.step is Step.CONFIRM
    assert c.turn("yes that's right") is None and c.step is Step.DONE


def test_wrong_length_skips_the_read_back():
    c, say = start("my order number is 4577", fmt=Format(5, 5))
    assert say is Say.WRONG_LENGTH and c.step is Step.RETRY


def test_damage_skips_the_read_back():
    c, say = start("my order number is 4577 double")
    assert say is Say.RETRY
    assert c.turn("4 5 7 7 1", damaged=True) is Say.KEYPAD


def test_keys_are_ignored_unless_the_keypad_is_open():
    c, _ = start()
    assert c.keys("99999") is False and c.number == "45771"


def test_no_sequence_of_replies_accepts_a_number_nobody_confirmed():
    rng = random.Random(4)
    replies = ["", "no", "hmm", "no it's 1234", "4321", "double", "that's not right", "seven"]
    for _ in range(3000):
        c, _ = start(keypad=rng.random() < 0.5)
        for _ in range(6):
            before = c.number
            r = rng.choice(replies)
            c.turn(r, damaged=rng.random() < 0.2)
            if c.step is Step.DONE:
                assert r == "4321" and before == "4321"  # only by repeating what had just been read back
                break


# Heard on Kaggle, seed 731904: "order" misheard and one digit of eleven lost, so the rest looks like a phone number.
def guess(text, fmt=None):
    ((kind, h),) = wanted(text)
    c = Capture(kind, fmt or Format(), True, guessed=guessed(kind, text))
    return c, c.start(h)


def test_an_order_number_that_looked_like_a_phone_number_can_still_be_given():
    for typed in (False, True):
        c, say = guess("It is odd a number six six five nine eight nine seven two seven one")
        assert say is Say.CHECK and c.guessed and c.kind is Kind.PHONE and c.turn("No, that's wrong") is Say.RETRY
        if typed:
            assert c.turn("mumble") is Say.KEYPAD and c.keys("66659897271")
        else:
            assert c.turn("six six six five nine eight nine seven two seven one") is Say.CHECK
        assert (c.step, c.kind, c.number) == (Step.CONFIRM, Kind.ORDER, "66659897271")  # read back with its new kind
        c.turn("yes")
        assert (c.step, c.kind, c.number, c.by) == (Step.DONE, Kind.ORDER, "66659897271", "keypad" if typed else "voice")


def test_a_doubled_key_never_makes_an_order_number_out_of_a_phone_number():
    c, _ = guess("98450 12345")
    c.turn("no")
    assert c.turn("9845 01234") is Say.KEYPAD and c.kind is Kind.PHONE  # a digit short: not an order number
    assert not c.keys("984501234") and c.keys("98450123455") and c.step is Step.CONFIRM
    assert c.turn("no") is Say.KEYPAD and c.keys("9845012345") and c.step is Step.CONFIRM and c.kind is Kind.PHONE
    c.turn("yes")
    assert (c.step, c.kind, c.number) == (Step.DONE, Kind.PHONE, "9845012345")


def test_typing_ends_when_the_caller_keeps_saying_no():
    c, _ = guess("98450 12345")
    c.turn("no"), c.turn("mumble")
    assert c.keys("9845012345") and c.turn("no") is Say.KEYPAD and c.keys("9845012345") and c.turn("no") is Say.GAVE_UP


def test_a_retry_with_a_digit_too_many_can_go_back_to_a_phone_number():
    c, _ = guess("98450 12345")
    c.turn("no")
    assert c.turn("9845 0123 455") is Say.CHECK and c.kind is Kind.ORDER
    assert c.turn("no") is Say.KEYPAD and c.guessed  # so the screen asks for "the full number", not for an order number
    assert c.keys("9845012345") and c.kind is Kind.PHONE


def test_the_caller_can_correct_the_kind():
    c, _ = guess("The ADID is 9845012345")
    assert c.guessed and c.kind is Kind.PHONE
    assert c.turn("no it's my order number") is Say.CHECK and (c.kind, c.number) == (Kind.ORDER, "9845012345")
    c.turn("yes")
    assert c.step is Step.DONE and c.kind is Kind.ORDER
    c, _ = guess("98450 12345")
    assert c.turn("No, my order number is 98450123456") is Say.CHECK and (c.kind, c.number) == (Kind.ORDER, "98450123456")
    c, _ = guess("98450 12345")
    assert c.turn("yes, and my order number is 457712") is Say.YES_NO and c.number == "9845012345"  # not a correction
    c, _ = guess("4577 1234 5")
    assert c.kind is Kind.ORDER and c.turn("yes") is None and c.step is Step.DONE


def test_mentioning_an_order_changes_nothing():
    for said in ("yes, I want to know where my order is", "it is about my order", "I am a customer", "yes what about my order number"):
        c, _ = guess("98450 12345")
        c.turn(said)
        assert c.kind is Kind.PHONE and c.number == "9845012345", said


def test_a_corrected_kind_can_be_corrected_back_and_is_still_read_back_when_typed():
    c, _ = guess("98450 12345")
    assert c.turn("it's my order number") is Say.CHECK and c.kind is Kind.ORDER
    assert c.turn("no, it's my phone number") is Say.CHECK and c.kind is Kind.PHONE
    assert c.turn("it's not a phone number, it's my order number") is Say.CHECK and c.kind is Kind.ORDER
    c.turn("no"), c.turn("mumble")
    assert c.step is Step.KEYPAD and c.keys("9845012345") and c.step is Step.CONFIRM and c.kind is Kind.ORDER


def test_a_named_number_is_not_a_guess():
    for text in ("my phone number is 98450 12345", "my order number is 98450123456", "The Oder ID is 45771"):
        c, _ = guess(text)
        assert not c.guessed
    c, say = guess("98450 123456", Format(7, 7))  # this business has no order number that long
    assert say is Say.WRONG_LENGTH


@pytest.mark.parametrize("name", ["Oder", "odor", "Odder", "Deodor", "Peodor"])
def test_a_misheard_order_id_is_still_an_order_id(name):
    assert wanted(f"The {name} ID is 9130706023")[0][0] is Kind.ORDER
    assert wanted(f"{name} ID is [removed]") == [(Kind.ORDER, None)]
    assert wanted("there is a bad odor, reach me on 98450 12345")[0][0] is Kind.PHONE


def test_records_keep_how_many_digits_were_heard_and_not_which():
    assert counted("no it's 98450 12346") == "no it's [10 digits]"
    assert counted("six six five nine") == "[4 digits]" and counted("yes that's right") == "yes that's right"
    assert counted("457712 not 457711", {"457712"}) == "457712 not [6 digits]"
    assert counted("char paanch saat") == counted("seven three zero", every=False) == "[3 digits]"
    for harmless in ("100 Mbps for 599 rupees", "two thousand four hundred rupees", "from nine to five thirty", "15 December 2026", "I want to go too"):
        assert counted(harmless, every=False) == harmless
    line = "Sorry, please say the whole number again in one go, without double or triple."
    assert counted(line) == line


def test_a_yes_can_be_taken_back():
    for said in ("no wait", "No, that's wrong.", "wait no", "no no wait that's not right", "sorry no that's wrong", "wait, that's wrong"):
        assert TAKES_BACK.match(said), said
    for said in ("no", "wait", "no thank you", "no I don't have it", "no that's all", "no my phone number is 98450 12345", "that's right"):
        assert not TAKES_BACK.match(said), said


def test_an_order_id_heard_as_one_word():
    """Kaggle, seed 584027, row 188: confirmed with the right digits, but as a phone number."""
    text = "The Oderid is eight four nine four zero four six five six three"
    ((kind, h),) = wanted(text)
    assert kind is Kind.ORDER and h.digits == "8494046563" and not guessed(kind, text)
    assert wanted("I paid for it, call me on 98450 12345")[0][0] is Kind.PHONE
