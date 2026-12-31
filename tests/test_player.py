import asyncio
import time

import numpy as np
import pytest

from voice_agent.overlap import AGAIN, HOLD, Over, corrects, meaning, sounds_finished
from voice_agent.player import LEAD_S, Player

RATE = 24000


def sound(seconds, level=5000):
    return np.full(int(RATE * seconds), level, "int16").tobytes()


def play(test):
    async def main():
        out = []

        async def send(pcm):
            out.append((time.monotonic(), pcm))

        p = Player(send, RATE)
        p.start()
        try:
            await test(p, out)
        finally:
            await p.stop()

    asyncio.run(main())


def test_it_keeps_real_time_and_reaches_marks_in_order():
    async def t(p, out):
        done, t0 = [], time.monotonic()
        p.add(sound(0.3))
        p.mark(lambda: done.append(("one", time.monotonic() - t0)))
        p.add(sound(0.2))
        p.mark(lambda: done.append(("two", time.monotonic() - t0)))
        await asyncio.sleep(0.7)
        assert [n for n, _ in done] == ["one", "two"] and 0.28 < done[0][1] < 0.36 and 0.47 < done[1][1] < 0.58 and not p.busy
        assert sum(len(x) for _, x in out) == len(sound(0.5))

    play(t)


def test_a_pause_is_quick_and_going_on_skips_nothing():
    async def t(p, out):
        words = b"".join(sound(0.15, 4000 + i) + sound(0.04, 0) for i in range(5))
        p.add(words)
        await asyncio.sleep(0.42)
        p.pause()
        paused = time.monotonic()
        await asyncio.sleep(0.2)
        assert out[-1][0] - paused < 0.03 and p.busy
        n = len(out)
        p.resume()
        await asyncio.sleep(1.0)
        again = np.frombuffer(out[n][1], "int16")
        assert np.abs(again).max() < 300  # starts in the gap before the word that was cut
        levels = {int(v) for _, x in out for v in np.unique(np.frombuffer(x, "int16")) if v}
        assert levels == {4000, 4001, 4002, 4003, 4004} and not p.busy

    play(t)


def test_what_was_heard_is_known_to_a_word():
    async def t(p, out):
        p.begin()
        p.add(sound(0.3))
        p.words("one two three,")
        p.add(sound(0.4))
        p.words("four five six seven.")
        p.mark(lambda: pytest.fail("cut, so never reached"))
        await asyncio.sleep(0.5)
        assert p.heard() in ("one two three, four", "one two three, four five")
        assert p.left_s == pytest.approx(0.2, abs=0.05)
        assert p.cut().startswith("one two three, four") and not p.busy
        await asyncio.sleep(0.3)
        assert out[-1][0] - out[0][0] < 0.5 + LEAD_S

    play(t)


SAID = "Our support line is open from 8 am to 10 pm, every day."


@pytest.mark.parametrize("heard,asked,second,what", [
    ("", False, False, Over.GO_ON), ("", False, True, Over.CUT), ("haan", False, False, Over.GO_ON), ("okay okay", False, False, Over.GO_ON),
    ("stop", False, False, Over.CUT), ("no", False, False, Over.CUT), ("wait", False, False, Over.CUT), ("I want something else", False, False, Over.CUT),
    ("support line is open from", False, False, Over.GO_ON), ("yes", True, False, Over.ANSWER), ("okay but how much", False, False, Over.CUT),
])
def test_what_a_sound_over_the_agent_means(heard, asked, second, what):
    assert meaning(heard, SAID, asked, second) is what


def test_over_a_number_being_read_back():
    said = "I heard four five seven, seven one two, is that right? Please say yes that's right, or no that's wrong."
    for ok in ("yes that's right", "four five seven seven one", "haan", "is that right please say yes that's right"):
        assert not corrects(ok, said)
    for bad in ("no", "no it is four five eight", "wait wait", "nine nine eight"):
        assert corrects(bad, said)


@pytest.mark.parametrize("said", ["hold on", "one minute please", "wait let me check", "ok one second", "just a moment sir", "Hold on, let me check the back of the device."])
def test_hold_on(said):
    assert HOLD.match(said)


@pytest.mark.parametrize("said", ["can you repeat that", "say that again please", "sorry what did you say", "pardon", "repeat", "Could you repeat that slowly please?"])
def test_say_that_again(said):
    assert AGAIN.match(said)


@pytest.mark.parametrize("said", ["wait for the technician", "one minute ago it stopped", "repeat order please", "I said hold on to my order", "hold on do you repair fridges"])
def test_neither(said):
    assert not HOLD.match(said) and not AGAIN.match(said)


@pytest.mark.parametrize("said", ["how long does delivery take", "my internet is not working", "what do you sell", "I want to change my plan"])
def test_whole_sentences_wait_less(said):
    assert sounds_finished(said)


@pytest.mark.parametrize("said", ["I want to", "my order number is", "hello", "it is not working and", "I bought it from,", "call me on nine 8", "", None, "so I was um", "And I want someone to fix it"])
def test_unfinished_ones_wait_the_full_time(said):
    assert not sounds_finished(said)
