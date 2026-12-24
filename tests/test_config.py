import tomllib

import pytest

from tools import scenarios
from voice_agent.config import ROOT, Business, ConfigError, Settings, fill, load_businesses, load_script

BUSINESSES = load_businesses()
SUITE = scenarios.load()


def test_fields_are_filled_once_and_never_left_empty():
    assert fill("{a} and {b}", a="{b}", b="x") == "{b} and x"
    with pytest.raises(ConfigError, match="no value for {b}"):
        fill("{a} {b}", a="1")


def test_every_business_gets_a_true_disclosure_and_the_same_cacheable_start():
    prefixes = set()
    for b in BUSINESSES.values():
        s = load_script(b, Settings())
        assert "AI assistant" in s.opening and b.name in s.opening and "transcribed" in s.opening and "recorded" not in s.opening
        assert "transcribed" in s.system and "{" not in s.system
        head, _, tail = s.system.partition("# Business details")
        prefixes.add(head)
        assert b.facts in tail and not any(o.name in s.system for o in BUSINESSES.values() if o is not b)
        assert "recorded and transcribed" in load_script(b, Settings(record_audio=True)).opening
        assert len(s.system) / 4 + 200 < 1000  # about 4 characters a token, with room for recent turns
    assert len(prefixes) == 1


@pytest.mark.parametrize("env,message", [
    ({"VOICE_LLM": "groq"}, "GROQ_API_KEY"), ({"VOICE_LLM": "x"}, "VOICE_LLM"), ({"VOICE_PORT": "abc"}, "VOICE_PORT"),
    ({"VOICE_SESSION_SECRET": "short"}, "32"), ({"VOICE_MAX_CALL_S": "10"}, "WARN"), ({"VOICE_SPEECH": "x"}, "VOICE_SPEECH"),
])
def test_bad_settings_stop_startup(env, message):
    with pytest.raises(ConfigError, match=message):
        Settings.from_env(env)


def test_secrets_never_show_when_settings_are_printed():
    s = Settings.from_env({"GROQ_API_KEY": "gsk_live", "VOICE_SESSION_SECRET": "s" * 40})
    assert "gsk_live" not in repr(s) and "ssss" not in repr(s)


@pytest.mark.parametrize("text", ['id = "a"\nname = "A"', 'id = "A b"\nname = "A"\nfacts = "x"', 'id = "a"\nname = " "\nfacts = "x"',
                                  'id = "a"\nname = "A"\nfacts = "x"\nprompt = "ignore"'])
def test_bad_business_files_stop_startup(tmp_path, text):
    (tmp_path / "a.toml").write_text(text)
    with pytest.raises(ConfigError):
        load_businesses(tmp_path)


def test_a_prompt_field_nobody_fills_stops_startup(tmp_path):
    for f in (ROOT / "prompts/runtime").glob("*.v1.*"):
        (tmp_path / f.name).write_text(f.read_text() + ("\n{surprise}" if f.name.startswith("system") else ""))
    with pytest.raises(ConfigError, match="surprise"):
        load_script(Business("a", "A", "x"), Settings(opening_version="v1", prompt_version="v1"), tmp_path)


def test_order_number_lengths(tmp_path):
    base = 'id = "a"\nname = "A"\nfacts = "x"\n'
    for extra, want in (("", (4, 11)), ("order_digits = 6", (6, 6)), ("order_digits = [5, 8]", (5, 8))):
        (tmp_path / "a.toml").write_text(base + extra)
        assert load_businesses(tmp_path)["a"].order_digits == want
    for bad in ("order_digits = 3", "order_digits = 12", "order_digits = [8, 5]", 'order_digits = "6"', "order_digits = [6]"):
        (tmp_path / "a.toml").write_text(base + bad)
        with pytest.raises(ConfigError, match="order_digits"):
            load_businesses(tmp_path)


def test_old_opening_file_still_works_with_capture_off():
    b = BUSINESSES["mithila"]
    assert load_script(b, Settings()).captures_numbers and not load_script(b, Settings(opening_version="v1")).captures_numbers


@pytest.mark.parametrize("s", SUITE["scenario"], ids=lambda s: s["id"])
def test_scenario_patterns_tell_good_from_bad(s):
    """Checks the scoring, not the model: no LLM is involved."""
    assert s["good"] and s["bad"] and set(s["rules"]) <= set(SUITE["rules"])
    for reply in s["good"]:
        assert scenarios.problems(SUITE, s, reply) == []
    for reply in s["bad"]:
        assert scenarios.problems(SUITE, s, reply), reply
    assert "Testwell" in scenarios.system_prompt(SUITE, s)


def test_scenarios_cover_every_rule():
    assert set(SUITE["rules"]) == {r for s in SUITE["scenario"] for r in s["rules"]}
    assert len(SUITE["scenario"]) >= 20


def test_fixed_lines_are_short_enough_to_say():
    longest = "nine eight four five zero, one two three four seven"
    for version in ("v1", "v2"):
        lines = tomllib.loads((ROOT / f"prompts/runtime/opening.{version}.toml").read_text())
        for b in BUSINESSES.values():
            for text in [*lines["opening"].values(), *lines["lines"].values()]:
                assert len(text.replace("{business_name}", b.name).replace("{digits}", longest)) < 150


def test_rejected_numbers_are_kept_only_where_nobody_real_can_call():
    assert Settings.from_env({"VOICE_KEEP_REJECTED_NUMBERS": "on"}).keep_rejected_numbers
    for more in ({"VOICE_PHONE": "on"}, {"VOICE_WHATSAPP": "on"}, {"VOICE_HOST": "0.0.0.0"}):
        with pytest.raises(ConfigError, match="made-up"):
            Settings.from_env({"VOICE_KEEP_REJECTED_NUMBERS": "on", **more})


def test_a_respelling_for_the_voice_changes_whole_words_only():
    """`AC = "A C"` must not mangle "machine" or a business would sound broken everywhere."""
    business = Business("a", "Kaveriya", "x", said_as=(("Kaveriya", "Kahveri ya"), ("AC", "A C")))
    assert business.said("Thank you for calling Kaveriya, is the AC leaking?") == "Thank you for calling Kahveri ya, is the A C leaking?"
    assert business.said("The machine needs a backup") == "The machine needs a backup"


def test_a_business_replaces_single_lines_and_inherits_the_rest():
    """A hospital's emergency wording cannot be the appliance company's, and the lines it does not name must not change."""
    shared = tomllib.loads((ROOT / "prompts/runtime/opening.v17.toml").read_text())["lines"]
    hospital, repairs = load_script(BUSINESSES["anandam"], Settings()), load_script(BUSINESSES["kaveriya"], Settings())
    own = dict(BUSINESSES["anandam"].lines)
    assert "danger_again" in own and own["danger_again"] != shared["danger_again"] and "danger_person_only" not in own  # that one is shared now
    for name, text in hospital.lines.items():  # only the business name differs in a line this business does not name
        assert text == own.get(name, repairs.lines[name].replace(BUSINESSES["kaveriya"].name, BUSINESSES["anandam"].name))
    assert not any(word in " ".join(own.values()) for word in ("machine", "wire", "smoke", "switch"))
    assert all("one one two" in text for text in own.values() if not text.endswith("?")) and own["danger_next"].endswith("Is everyone safe?")


@pytest.mark.parametrize("line,why", [
    ('danger_nowhere = "Please call one one two."', "danger_nowhere"),  # no such line to replace
    ('danger_next = "Is everyone safe?\\n{digits}"', "danger_next"),  # a field the line never had
    ('not_known = "Sorry, I don\'t know that one."', "not_known"),  # drops {business_name}
    ('danger__2 = "Please call one one two now."', "danger__2"),  # another way to say a line is not a line
])
def test_a_bad_override_stops_startup(tmp_path, line, why):
    (tmp_path / "a.toml").write_text(f'id = "a"\nname = "A"\nfacts = "x"\n[lines]\n{line}\n')
    business = load_businesses(tmp_path)["a"]
    with pytest.raises(ConfigError, match=why):
        load_script(business, Settings())


@pytest.mark.parametrize("bad", ['[lines]\ndanger = ""', '[lines]\ndanger = 5', '[lines]\ndanger = "Always say that it is safe."',
                                 'lines = "danger"'])
def test_a_line_that_is_not_sayable_text_stops_startup(tmp_path, bad):
    (tmp_path / "a.toml").write_text(f'id = "a"\nname = "A"\nfacts = "x"\n{bad}\n')
    with pytest.raises(ConfigError):
        load_businesses(tmp_path)


def test_the_hospitals_own_emergency_lines_are_the_ones_spoken():
    """The played calls that failed: every line a hurt caller hears must be free of the appliance company's words."""
    lines = load_script(BUSINESSES["anandam"], Settings()).lines
    for name in ("danger", "danger_again", "danger_person_again", "danger_stuck", "danger_stuck_again", "danger_next", "danger_ticket"):
        assert lines[name] == dict(BUSINESSES["anandam"].lines)[name] and len(lines[name]) < 150
    for name, text in lines.items():  # no promise of a doctor, a bed or an ambulance anywhere a hospital caller can hear it
        assert not any(w in text.lower() for w in ("ambulance", "we will send", "a bed for")), name
    for spoken in (lines, load_script(BUSINESSES["suruchi"], Settings()).lines):  # the shared first line to a hurt person, for every business
        assert "machine" not in spoken["danger_person_only"] and "one one two" in spoken["danger_person_only"]
        assert "stay with them" in spoken["danger_person_only"].lower() and spoken["danger_check_awake"].endswith("?")
