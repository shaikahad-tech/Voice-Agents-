"""Test texts. Everything is seeded, so every run uses the same words."""

import random

DIGITS = "zero one two three four five six seven eight nine".split()
FIRST = """Venkatesh Priyanka Arjun Lakshmi Mohammed Ananya Harpreet Sourav Deepika Raghavendra Fatima Karthik Sneha
Gurpreet Meenakshi Abhishek Ishita Rajeshwari Imran Kavya Subramaniam Pooja Nikhil Bhavana Yusuf Swati Chandrasekhar
Aishwarya Tejas Zainab""".split()
LAST = """Iyer Chatterjee Reddy Khan Patel Mukherjee Singh Nair Deshpande Banerjee Krishnan Sharma Gowda Qureshi
Kulkarni Pillai Agarwal Bhat Joshi Naidu Ansari Menon Rao Yadav Das Hegde Mishra Shetty Varma Thakur""".split()
GENERAL = """My internet connection stops working every evening
I want to change the delivery address for my parcel
The machine is making a loud noise and leaking water
Can you please tell me when the shop will open
I have already restarted the router but the light is still red
Please connect me to a person because this is not helping
The payment failed but the money was deducted from my account
I did not receive any message after placing the order
My washing machine is not draining the water properly
How long will it take for the technician to come
I would like to cancel the booking I made yesterday
The app is showing an error when I try to log in
Is there any charge for changing my plan
The product I received is damaged and I want a replacement
Could you repeat that slowly please
Hold on let me check the back of the device
The remote control is not working even after changing the batteries
I need a copy of my invoice for the office
Your delivery boy did not come to my house today
What documents do I need for the warranty claim
The screen goes black as soon as I switch it on
I am calling about the complaint I raised last week
Please send the repair person in the morning
My mother is a senior citizen and she needs help with the settings
The air conditioner is running but the room is not getting cold
Do you deliver to villages near Coimbatore
I tried that already and it did not work
The battery drains very fast after the update
I want to know the balance on my account
Thank you that solved my problem""".split("\n")
REPLIES = """Your order {o} is out for delivery, and it should reach you by six this evening.
Thank you, {n}. I have found your account.
I can see a refund of {r} rupees, and it was processed on Monday.
I have noted your number as {p}. Is that correct?
Please switch off the router, wait ten seconds, and switch it on again.
I am sorry about that, {n}. Shall I raise a ticket for you?
Our shop is open from ten in the morning till eight at night, every day except Sunday.
Let me check that for you.
I do not have that information, but I can ask a colleague to call you back.
Is the light on the front of the machine green, or is it red?""".split("\n")


def speak_digits(digits, rng):
    """'577' -> 'five double seven', the way Indian callers say it."""
    out, i = [], 0
    while i < len(digits):
        run = 1
        while i + run < len(digits) and digits[i + run] == digits[i] and run < 3:
            run += 1
        word = DIGITS[int(digits[i])]
        if run > 1 and rng.random() < 0.8:
            out.append(("double " if run == 2 else "triple ") + word)
        else:
            out += [word] * run
        i += run
    return " ".join(out)


def _number(rng, length, first="123456789"):
    d = rng.choice(first)
    while len(d) < length:
        d += d[-1] * rng.choice([1, 2]) if rng.random() < 0.3 else rng.choice("0123456789")
    return d[:length]


def stt_texts(seed=7):
    """[{kind, text, expect}], 30 per kind. expect is what must be heard exactly.

    order and phone are deliberately heavy on double and triple. plain has neither, nor repeated digits: it shows
    what asking for digits one at a time would gain, and takes no part in the selection (decision 23).
    """
    rng, out = random.Random(seed), []
    for i in range(30):
        d = _number(rng, rng.choice([5, 6, 7, 8]))
        prefix = "".join(rng.choice("ABDKRST") for _ in range(2)) if i % 3 == 0 else ""
        spoken = " ".join([*prefix, speak_digits(d, rng)])
        lead = ["My order number is", "The order ID is", "It is order number"][i % 3]
        out.append({"kind": "order", "text": f"{lead} {spoken}", "expect": (prefix + d).lower()})
    for i in range(30):
        d = _number(rng, 10, "6789")
        spoken = speak_digits(d[:5], rng) + ", " + speak_digits(d[5:], rng)
        lead = ["My phone number is", "You can call me on", "The registered mobile is"][i % 3]
        out.append({"kind": "phone", "text": f"{lead} {spoken}", "expect": d})
    for i in range(30):
        name = f"{FIRST[i]} {LAST[i]}"
        lead = ["My name is", "This is", "The account is in the name of"][i % 3]
        out.append({"kind": "name", "text": f"{lead} {name}", "expect": name.lower()})
    out += [{"kind": "general", "text": t, "expect": t.lower()} for t in GENERAL]
    for _ in range(30):
        n, d = rng.choice([6, 8, 10]), rng.choice("123456789")
        while len(d) < n:
            d += rng.choice([c for c in "0123456789" if c != d[-1]])
        groups = [" ".join(DIGITS[int(c)] for c in d[k : k + 3]) for k in range(0, n, 3)]
        out.append({"kind": "plain", "text": f"The number is {', '.join(groups)}", "expect": d})
    return out


def tts_texts(seed=11):
    """30 replies under 150 characters; at least 10 different caller names."""
    rng, out = random.Random(seed), []
    for i in range(30):
        name = f"{['Miss', 'Mister'][i % 2]} {FIRST[i - 1]} {LAST[-i]}"
        t = REPLIES[i % 10].format(
            o=speak_digits(_number(rng, 6), rng),
            n=name,
            r=rng.choice(["two thousand four hundred", "nine hundred and fifty", "one lakh twenty thousand"]),
            p=speak_digits(_number(rng, 10, "6789"), rng),
        )
        if i % 10 in (7, 9):
            t = f"{name}, {t[0].lower()}{t[1:]}"
        assert len(t) < 150, t
        out.append(t)
    return out
