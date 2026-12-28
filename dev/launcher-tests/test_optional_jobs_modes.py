"""Optional jobs per mode (2026-12-27, Hurami: "include randomized and hardcore modes (if switched on in the launcher)
but keep it off for era and era +"): main.ENABLE_SCH_DNC and main.ENABLE_GEO_RUN follow the player's own switch in an
Iron, Steel, Silver or Randomized session (with and without permadeath) and are off in an Era or Era+ session.
No screen needed. Run:  python dev\\launcher-tests\\test_optional_jobs_modes.py"""
import os
import sys

KIT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, KIT)
import launcher_core as core
import launcher_hardcore as hardcore
import launcher_settings as settings

KEYS = ("main.ENABLE_SCH_DNC", "main.ENABLE_GEO_RUN")
count = 0


def check(condition, what):
    global count
    assert condition, what
    count += 1


def session(mode, perma, value):
    rates = dict(core.RATE_DEFAULTS)
    for key in KEYS:
        rates[key] = value
    return hardcore.session_rates(KIT, rates, mode, perma)


for key in KEYS:
    check(core.RATE_DEFAULTS[key] == 0, key + ": off by default")
    check(key not in hardcore.SESSION_EXTRAS["all"], key + ": not decided for every mode")
    check(hardcore.SESSION_EXTRAS[hardcore.ERA][key] == 0, key + ": off for Era and Era+")
    for mode in (1, 2, 3, 4, "perma"):
        check(key not in hardcore.SESSION_EXTRAS[mode], "%s: the player's choice in mode %s" % (key, mode))
    for mode, perma, name in ((1, False, "Iron"), (2, False, "Steel"), (3, False, "Silver"), (4, False, "Randomized"),
                              (4, True, "Randomized with permadeath")):
        check(session(mode, perma, 1)[key] == 1, "%s: on stays on in %s" % (key, name))
        check(session(mode, perma, 0)[key] == 0, "%s: off stays off in %s" % (key, name))
    for perma, name in ((False, "Era"), (True, "Era+")):
        check(session(hardcore.ERA, perma, 1)[key] == 0, "%s: off in %s though the switch is on" % (key, name))
    tip = next(entry["tip"] for entry in settings.SETTINGS if entry["key"] == key)
    check("Not for Era or Era+ characters" in tip and "Hardcore" not in tip, key + ": the tip names Era and Era+ only")

print("optional jobs modes: %d checks passed" % count)
