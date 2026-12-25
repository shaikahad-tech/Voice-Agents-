import re

import pytest

from voice_agent.redact import REMOVED, redact

GONE = [
    "My card number is 4532 0151 1283 0366",
    "4532015112830366",
    "it's four five three two, zero one five one, one two eight three, zero three double six",
    "card is 4532-0151-1283-036",  # one digit lost by speech recognition
    "my aadhaar is 2345 6789 0123",
    "Aadhar number two three four five six seven eight nine zero one two three",
    "two three four five. six seven eight nine, uh, zero one two three",  # split by a pause
    "two three for five six seven ate nine zero one to three",  # misheard digits
    "My Aadhaar is two three four five six it nine zero one two three four",  # "it" for eight
    "two three four five six seven eight nine zero one two eat",  # misheard at the end
    "two three foot five six seven eat nine zero one fire three",
    "adhar number is 2345 6789 01",
    "my aadhaar number is triple four double five six seven eight nine one two",
    "The OTP is 482913",
    "OTP four eight two nine one three",
    "o t p is 48 29 13",
    "482913 is the OTP",
    "my one time password is double four nine one",
    "my PIN is 4521",
    "UPI pin four five two one",
    "ATM pin code is 4521",
    "CVV 123",
    "my card number is 4532015112830366 and the CVV is 123",
    "my password is blue tiger 22",
    "Password: hunter2",
    "the OTP sent to my phone is four eight two nine one three",
    "the OTP I received on my mobile is 482913",
    "the OTP that I got on the app just now is 482913",
    "I got an OTP for my order it is 482913",
    "the OTP came on my mobile number it is 482913",
    "my UPI pin code is 482913",
    "my card number is 4532 okay 0151 okay 1283 okay 0366",
    "my aadhaar is 2345 yes 6789 yes 0123",
    "My Aadhaar for the mobile number is 2345 6789 01",
    "the password for my wifi is tiger22",
    "my otp is chaar aath do nau ek teen",
    "OTP is four hundred eighty two nine hundred thirteen",
    "otp is four eight two foot",
    "the OTP for my order is 482913",
    "OTP for my account is four eight two nine one three",
    "the PIN for my bank account is 4521",
    "CVV for the bill is 123",
    "482913 that is the OTP",
    "four eight two nine one three came as OTP",
    "my account is 482913 that is the OTP",
    "OTP four eight, wait, two nine, wait, one three",
    "my card number is 4532 and after that 0151 and after that 1283 and after that 0366",
    "my aadhaar is 2345 after that 6789 after that 0123",
    "my password is now tiger22",
    "my password tiger 22",
    "2345 6789 and then the rest is 0123",
    "the code is 482913",
    "my OTP is 9845012345",
    "my GPay pin code is 482913",
    "the PhonePe pin code is 482913",
    "the pin code for my UPI is 482913",
    "my password is not working it is tiger22",
    "my password is still hunter2",
    "my verification number is 482913",
    "the three digit number on the back of my card is 123",
    "the OTP for my order number is 482913",
    "OTP is for ate to nine",
    "it is 919845012345",  # phone or Aadhaar: unclear, so removed
]
KEPT = [
    "My phone number is 98450 12345",
    "call me on nine eight four five zero, one two three four five",
    "+91 98450 12345",
    "plus nine one nine eight four five zero one two three four five",
    "my mobile is 91 98450 12345",
    "09845012345",
    "98450 12345, nine eight four five zero one two three four five",
    "My order number is 45771",
    "order BK four five double seven one",
    "order number 12345678",
    "my pin code is 560034",
    "pin code five six zero zero three four",
    "the OTP did not come for order number 45771",
    "the OTP did not come, my phone number is 98450 12345",
    "my order number is 457712 and 98450 12345 is my phone number",
    "call me on 09845012345 for delivery",
    "my numbers are 98450 12345 and 98765 43210",
    "I was away from 15 12 2025 to 20 12 2025",
    "I forgot my password and my order number is 457712",
    "pin code 560034 it is Bangalore",
    "it shows error code 4521",
    "I asked for the OTP two times",
    "I am not getting OTP on 98450 12345",
    "call me back on 98450 12345 my card is not working",
    "I do not want one, do you have three",
    "I forgot my password",
    "my password is not working",
    "my password is wrong",
    "it costs 1,20,000 rupees",
    "the refund was two thousand four hundred rupees on the 12th of March 2026",
    "the card ending 4521 was charged",
    "I need one more for my mother and two for me",
    "I paid by card for order number 12345678",
    "nine eight four five zero one two three four five for delivery",
    "nine eight four five zero one two three four five to",
]


@pytest.mark.parametrize("text", GONE)
def test_secrets_are_removed(text):
    out = redact(text)
    assert "[removed]" in out
    left = out.replace("[removed]", "").lower()
    assert not any(c.isdigit() for c in left), out
    for word in ("tiger", "hunter", "four", "five", "eight", "seven", "nine", "chaar", "teen", "foot", "hundred"):
        assert word not in left, out


@pytest.mark.parametrize("text", KEPT)
def test_ordinary_numbers_survive(text):
    assert redact(text) == text


def test_only_the_secret_goes():
    assert redact("My order is 45771 and my OTP is 482913, please check") == "My order is 45771 and my OTP is [removed], please check"
    assert redact("Aadhaar 2345 6789 0123, phone 98450 12345") == "Aadhaar [removed], phone 98450 12345"
    assert redact("OTP is 482913 rupees 500").startswith("OTP is [removed]")
    assert redact(redact("my PIN is 4521")) == "my PIN is [removed]"


@pytest.mark.parametrize("text", [  # what the real engine made of an OTP or PIN, in three voices (decision 59)
    "I got an OT eight is four eight two nine one three", "I got an OTC it is four eight two nine one three", "Its four eight two nine one three dot fee",
    "It's four eight two nine one three Dotp", "My ATM fin is four eight two nine", "My OTV is four eight two nine one three",
    "My audifi is four eight two nine one three", "Myphen is four eight two nine", "Lysin is four eight two nine", "Myupersin is four eight two nine one three",
    "ODP four eight two nine one three", "Audifi number is four eight two nine one three", "Dotpi received is four eight two nine one three",
    "Dotp for my order is four eight two nine one three", "The codai received as four eight two nine one three",
    "They sent May four eight two nine one three", "The method four eight two nine one three",
])
def test_digits_nobody_named_are_removed(text):
    out = redact(text)
    assert "[removed]" in out and "two nine" not in out
    assert "two nine" not in redact(text, asked=True)  # not even as the answer to a question about a number


@pytest.mark.parametrize("text", [
    "my order number is four eight two nine one three", "The Odoid is four seven four five", "The Odda ID is one six one one one", "The audoid is seven five six five", "It is odd a number double nine seven nine",
    "four eight two nine one three", "it's four eight two nine one three", "four eight two nine one three is my order number",
    "the model number is seven three five one", "you can call me on nine eight four five zero one two three", "I waited three four days",
])
def test_digits_that_were_named_stay(text):
    assert redact(text) == text


D = "four eight two nine one three"


@pytest.mark.parametrize("text", [  # the Red Team's, on the first version of decision 59
    f"the audifi for order is {D}", f"my order audifi is {D}", f"my lysin id is {D}", f"I got a call from the bank and gave {D}",
    f"the audifi came on my phone it is {D}", "my lysin is 4829", "my lysin is forty eight twenty nine", f"audifi {D} 500 rupees", f"the audifi is {D}",
])
def test_an_order_word_nearby_does_not_keep_a_secret(text):
    for asked in (False, True):
        out = redact(text, asked=asked)
        assert "two nine" not in out and "4829" not in out and (asked or "twenty nine" not in out), out


@pytest.mark.parametrize("text", [
    "I paid 45000 for the sofa", "tracking number four five seven seven one two", "my order number which I got yesterday from your shop is four five seven seven one two",
    "my order number is four five seven seven one two", "it was bought in 2024", "my phone number is nine eight four five zero one two three four",
])
def test_named_numbers_are_not_over_removed(text):
    assert redact(text) == text


@pytest.mark.parametrize("text", ["no it's four five seven seven one two", "four five seven seven one two", "sorry four five seven seven one two", "nine eight four five zero one two three four"])
def test_answers_are_kept(text):
    assert redact(text, asked=True) == text


def test_the_agents_own_words_are_not_the_callers():
    for text in ("call emergency services on one one two now", "I heard four five seven, seven one two, is that right?"):
        assert redact(text, agent=True) == text
    assert "0366" not in redact("the card is 4532 0151 1283 0366", agent=True)


@pytest.mark.parametrize("text", ["the audifi I received is eight seven one nine zero nine", "my order P is four eight two nine one three", "my order TP is four eight two nine one three",
                                  "Lysin is one five one two two zero two five"])
def test_codes_that_look_like_dates_or_order_letters(text):
    assert "[removed]" in redact(text) and "[removed]" in redact(text, asked=True)


@pytest.mark.parametrize("said", ["the bank sent me the number {}", "it came on whatsapp {}", "message on phone is {}"])
def test_digits_that_arrived_in_a_message_are_removed(said):
    d = "four eight two nine one three"
    assert "nine" not in redact(said.format(d)) and d in redact(f"I received a message, my order number is {d}")


# The played calls of 2026-12-24: five restaurant callers and two at the hospital lost whole conversations to the OTP warning,
# because an ordinary price or closing time was read as a number nobody had named.
@pytest.mark.parametrize("text", [
    "two fifty", "It is two fifty for the mini thali", "four seventy", "eight twelve and eight thirteen", "eleven ... eleven at night",
    "one one two", "Eleven to twelve, and five to seven", "CBC 350 ... billing 7 to 9", "is it two fifty or three fifty",
    "we are open eleven to eleven", "the CBC is three fifty and billing is seven to nine", "so two fifty for the thali, right",
    "you said two fifty", "visiting hours are four to six", "ICU visiting is five to seven", "the OPD closes at eight thirty",
    "open from seven in the morning to eleven at night", "the thali is two fifty and the dosa is one eighty",
    "my slot was 9 to 12 and nobody turned up", "is icu visiting also 11 to 12 like the ward", "Tables are booked for 2 to 8 people",
])
def test_a_price_or_a_time_is_not_a_secret(text):
    assert redact(text) == text
    assert redact(text, asked=True) == text
    assert redact(text, agent=True) == text


@pytest.mark.parametrize("text", [  # the same shapes, where they are a secret after all
    "my OTP is eleven to twelve", "my PIN is nine to five", "my ATM pin is nine to five", "the CVV is two fifty",
    "my card number is eleven to twelve nine to five eight to four", "my aadhaar is eleven to twelve nine to five eight to four",
    "the audifi is eleven to twelve", "my lysin is four to nine", "Myphen is nine to five", "the Dotp is eleven to twelve",
    "they sent 11 to 12", "the bank sent me eleven to twelve", "it came on whatsapp five to seven", "they sent two fifty for the thali",
    "two three for five six seven ate nine zero one to three", "my order P is four eight two nine one three",
])
def test_a_time_or_a_price_never_hides_a_secret(text):
    for asked in (False, True):
        assert "[removed]" in redact(text, asked=asked), (text, asked)


@pytest.mark.parametrize("text", [
    "please call 112", "I will call one one two", "the helpline is 1906", "call 14416 for help", "call one one two now",
])
def test_the_emergency_numbers_are_never_secrets(text):
    assert redact(text) == text and redact(text, agent=True) == text


# Decision 93 named one shape it had let through, "it is eleven twelve at night": four digits handed over as two hour words, with no join
# word and no secret word anywhere. The Acceptor enumerated 93,312 hour-shaped sentences and found the shape let through everywhere, not
# once; neither direction of it had a test, and 1,493 green tests were green beside it (decision 94). Both directions are pinned here.
@pytest.mark.parametrize("text", [
    "it is eleven twelve at night", "eleven twelve at night", "ten twelve at night", "it is twelve eleven tonight",
    "he said ten eleven p m", "ten eleven in the morning", "twelve ten o clock", "eleven ten at noon",
    "it is 11 12 at night", "ten twelve at night, is that right",
])
def test_two_hours_run_together_are_not_a_time(text):
    for asked in (False, True):
        assert "[removed]" in redact(text, asked=asked), (text, asked)


@pytest.mark.parametrize("text", [  # the same digits, said the way a business and a caller really say a time, stay
    "it is eleven to twelve at night", "eleven to twelve at night", "that is ten to one", "he said ten to one",
    "that is ten and eleven", "it is ten thirty tonight", "eleven forty five at night", "twelve fifteen in the morning",
    "eleven ... eleven at night", "we close at eleven at night", "we are open eleven twelve at night",
    "our timings are eleven twelve at night", "the visiting slots are 9 to 12, 12 to 3, and 3 to 6",
    "visits are in slots 9 to 12, 12 to 3, and 3 to 6",
])
def test_the_times_a_business_says_are_kept(text):
    assert redact(text) == text
    assert redact(text, asked=True) == text
    assert redact(text, agent=True) == text


# The hospital's own bed rates, as the agent speaks them: four four-digit figures inside five words reached the twelve-digits-together
# rule, which agent=True does not gate, so three of the four were spoken as "[removed]" to the caller (decision 94). call.py redacts
# every LLM reply with agent=True and speaks what comes back.
@pytest.mark.parametrize("text", [
    "A general ward bed is 2,000 rupees a day, twin sharing 3,500, a single room 5,500, and intensive care 9,000.",
    "Ward visiting is from 11 am to 12 noon, and again from 5 pm to 7 pm, every day.",
    "A general consultation costs 600 rupees, a specialist consultation 900 rupees, and a new hospital card 100 rupees.",
])
def test_the_businesss_own_figures_survive_on_the_agent_path(text):
    assert redact(text, agent=True) == text


NUMBER = re.compile(r"\d[\d, ]*\d|\d")


# Figures judged harmless are set aside and put back at the end. They were put back by popping a list, so a later removal that swallowed
# some of the places they came from left a survivor holding somebody else's figure: the caller's "6" came back as "12, 12", in the text
# that reaches the LLM, the ticket and the log (decision 94).
@pytest.mark.parametrize("text", [
    "visits are in slots 9 to 12, 12 to 3, and 3 to 6",
    "visits are in slots 9 to 12, 12 to 3, 3 to 6, and 6 to 9",
    "the slots are 9 to 12, 12 to 3, and 3 to 6",
    "slots 9 to 12, 12 to 3, and 3 to 6 and my otp is 482913",
    "my order number is 45771, the otp is 482913, my phone is 98450 12345",
    "the thali is 250 rupees, my phone is 98450 12345, my pin is 4521",
    "pin code 560034, my phone is 98450 12345, the code is 482913",
])
def test_no_figure_is_put_back_that_nobody_said(text):
    for kw in ({}, {"asked": True}, {"agent": True}):
        out = redact(text, **kw)
        for m in NUMBER.finditer(out.replace(REMOVED, " ")):
            assert m.group().strip(" ,") in text, (kw, out)
