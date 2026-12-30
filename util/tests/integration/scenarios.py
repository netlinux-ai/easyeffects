"""The integration tests. Each one gets a Context, see run.py."""

import json
import random
import re
import subprocess
import sys
import time
from collections import namedtuple
from pathlib import Path

import numpy as np

import audio
from session import SINK, SOURCE, Skip, check, wait_for

Test = namedtuple("Test", "run modes gui cases")
TESTS = {}
BOTH = ("nodes", "single")


def test(modes=BOTH, gui=False, cases=None):
    def register(function):
        TESTS[function.__name__] = Test(function, modes, gui, cases)
        return function
    return register


def cases():
    for function, t in TESTS.items():
        for case in t.cases or [None]:
            yield (f"{function}.{case}" if case else function), function, t.modes


OUTPUT = {"outputDevice": "speakers", "useDefaultOutputDevice": False}
NO_INPUT = {"enableInputPipeline": False}


def begin(session, presets=None, load=None, **settings):
    """Start with a virtual sound card called speakers."""
    session.add_device("speakers")
    for name, effects in (presets or {}).items():
        session.write_preset(name, effects)
    session.write_settings(**{"StreamOutputs": OUTPUT, "EffectsPipelines": NO_INPUT, **settings})
    session.start()
    if load:
        session.load_preset(load)


def bands(**gains):
    """An equalizer channel. band=(frequency, gain)"""
    return {f"band{i}": {"type": "Bell", "mode": "APO (DR)", "slope": "x1", "solo": False, "mute": False,
                         "frequency": float(f), "gain": float(g), "q": 1.5, "width": 4.0}
            for i, (f, g) in enumerate(gains.values())}


def equalizer(**gains):
    return {"mode": "IIR", "num-bands": len(gains), "split-channels": False, "left": bands(**gains),
            "right": bands(**gains)}


COMPRESSOR = {"threshold": -24.0, "ratio": 8.0, "attack": 10.0, "release": 80.0, "makeup": 0.0}
BOOST = equalizer(low=(100, 15), high=(4000, 6))


# Start and stop


@test()
def start_and_quit(t, name):
    """Starts, creates only the devices it should, answers commands and quits."""
    with t.session() as s:
        begin(s)
        ours = s.graph().ours()
        expected = [SINK] if t.mode == "single" else [SINK, "ee_soe_output_level", "ee_soe_spectrum"]
        check(ours == expected, f"unexpected nodes: {ours}")
        for value in ("1", "2"):
            s.command("--bypass", value)
            wait_for(f"bypass to be reported as {value}", lambda: s.command("--bypass", "3").stdout.strip() == value, 5)
        s.stop()
        check(not s.graph().ours(), "nodes were left behind")


@test()
def start_repeatedly(t, name):
    """Starts and quits many times. Finds races between threads at startup."""
    with t.session() as s:
        begin(s)
        s.stop()
        for _ in range(9):
            s.start()
            s.stop()


@test()
def second_instance(t, name):
    """A second launch talks to the first one instead of starting again."""
    with t.session() as s:
        begin(s)
        before = s.graph().ours()
        s.command("--hide-window")
        s.check_alive()
        check(s.graph().ours() == before, "the second launch changed our nodes")
        s.stop()


@test()
def settings_survive_restart(t, name):
    """The pipeline and the last preset are there after a restart."""
    with t.session() as s:
        begin(s, {"mine": [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)]}, load="mine")
        s.stop()
        check(re.search(r"^plugins=equalizer#0,compressor#0$", s.read_settings(), re.M), "the pipeline was not saved")
        s.start()
        # The answer is empty when the application takes more than 0.5 s to reply
        wait_for("the last preset", lambda: s.command("-a", "output").stdout.strip() == "mine", 5)
        s.stop()


def has_memory_checker(binary):
    return "asan" in subprocess.run(["ldd", binary], capture_output=True, text=True).stdout


# Sound. These have a known right answer, so they do not need a reference.


@test()
def passthrough(t, name):
    """Without effects every sample arrives unchanged."""
    if has_memory_checker(t.binary):
        raise Skip("the memory checker is too slow, and audio is lost when the sound starts")
    with t.session() as s:
        begin(s)
        signal = audio.rich(3)
        out = s.capture(audio.padded(signal))
        d = audio.difference_db(audio.padded(signal), out)
        t.note(f"difference {d:.0f} dB")
        check(d < -120, f"the audio was changed: {d:.1f} dB")
        s.stop()


def measured(t, effect, parameters, signal):
    with t.session() as s:
        begin(s, {"p": [(f"{effect}#0", parameters)]}, load="p")
        if s.missing_plugin():
            raise Skip("the plugin is not installed")
        out = s.capture(audio.padded(signal))
        s.stop()
    check(len(audio.trim(out)) > audio.RATE, "no sound reached the output device")
    return out


@test(cases=("gain", "equalizer", "delay", "filter", "limiter", "gate", "pitch", "convolver"))
def known(t, name):
    """An effect does what its controls say, measured on the output."""
    kind = name.split(".")[1]
    if kind == "gain":
        signal = audio.stereo(audio.tone(1000, 2, -20))
        change = audio.rms_db(audio.middle(measured(t, "equalizer", {**equalizer(a=(1000, 0)), "output-gain": -6.0},
                                                    signal))) - audio.rms_db(audio.middle(signal))
        t.note(f"-6 dB gave {change:.2f} dB")
        check(abs(change + 6) < 0.05, f"expected -6 dB, got {change:.2f}")
    elif kind == "equalizer":
        for f, expected in ((1000, 9.0), (12000, 0.0)):
            signal = audio.stereo(audio.tone(f, 2, -30))
            change = audio.rms_db(audio.middle(measured(t, "equalizer", equalizer(a=(1000, 9)), signal)))
            change -= audio.rms_db(audio.middle(signal))
            t.note(f"{f} Hz {change:+.2f} dB")
            check(abs(change - expected) < 0.3, f"at {f} Hz expected {expected} dB, got {change:.2f}")
    elif kind == "delay":
        signal = audio.rich(2)
        signal[:, 1] = signal[:, 0]
        out = measured(t, "delay", {"mode-l": "Time", "mode-r": "Time", "time-l": 0.0, "time-r": 10.0, "dry-l": -80.01,
                                    "dry-r": -80.01, "wet-l": 0.0, "wet-r": 0.0}, signal)
        ms = audio.lag(out[:, 1], out[:, 0]) * 1000 / audio.RATE
        t.note(f"10 ms gave {ms:.2f} ms")
        check(abs(ms - 10) < 0.05, f"expected 10 ms, got {ms:.2f}")
    elif kind == "filter":
        out = measured(t, "filter", {"type": "Low-pass", "mode": "RLC (BT)", "slope": "x2", "frequency": 500.0},
                       audio.stereo(audio.tone(100, 2, -20) + audio.tone(8000, 2, -20)))
        low, high = (audio.level_at(audio.middle(out)[:, 0], f) for f in (100, 8000))
        t.note(f"100 Hz {low:.1f} dB, 8 kHz {high:.1f} dB")
        check(abs(low + 20) < 1 and high < -60, f"it is not a low-pass filter: {low:.1f} dB, {high:.1f} dB")
    elif kind == "limiter":
        out = measured(t, "limiter", {"threshold": -12.0, "gain-boost": False, "alr": False},
                       audio.stereo(audio.tone(440, 2, -2)))
        peak = audio.peak_db(audio.middle(out))
        t.note(f"peak {peak:.2f} dB")
        check(-13 < peak < -11.9, f"the limit is -12 dB but the peak is {peak:.2f}")
    elif kind == "gate":
        quiet, loud = audio.tone(440, 1.5, -50), audio.tone(440, 1.5, -10)
        out = audio.trim(measured(t, "gate", {"curve-threshold": -30.0, "reduction": -40.0},
                                  audio.stereo(np.concatenate([loud, quiet, loud]))), 1e-2)
        n = audio.RATE // 2
        middle = len(out) // 2
        level = audio.rms_db(out[middle - n // 2:middle + n // 2])
        t.note(f"quiet part {level:.0f} dB")
        check(level < -75, f"the gate did not close: {level:.1f} dB")
        check(audio.rms_db(out[n // 2:n]) > -14, "the gate is closed in the loud part")
    elif kind == "pitch":
        out = measured(t, "pitch", {"semitones": 12.0, "dry": -80.01, "wet": 0.0}, audio.stereo(audio.tone(440, 3)))
        f = audio.frequency(audio.middle(out)[:, 0])
        t.note(f"440 Hz became {f:.0f} Hz")
        check(abs(f - 880) < 9, f"expected 880 Hz, got {f:.1f}")
    elif kind == "convolver":
        with t.session() as s:
            impulse = np.zeros((2400, 2))
            impulse[0] = 0.5
            impulse[1200] = 0.25
            s.write_impulse("echo", impulse)
            begin(s, {"p": [("convolver#0", {"kernel-name": "echo", "autogain": False, "ir-width": 100, "dry": -100.0,
                                             "wet": 0.0})]}, load="p")
            signal = audio.rich(2)
            out = s.capture(audio.padded(signal))
            s.stop()
        x = audio.padded(signal)
        expected = 0.5 * x
        expected[1200:] += 0.25 * x[:-1200]
        d = audio.difference_db(expected, out)
        t.note(f"difference from the calculated result {d:.0f} dB")
        check(d < -60, f"the convolution is wrong: {d:.1f} dB")


EFFECTS = {
    "autogain": {"target": -15.0}, "autotune": {}, "bass_enhancer": {"amount": 6.0}, "bass_loudness": {},
    "compressor": COMPRESSOR, "crossfeed": {"fcut": 700, "feed": 6.0}, "crosstalk_canceller": {},
    "crusher": {"bit-reduction": 6.0},
    "crystalizer": {f"band{i}": {"intensity": 6.0, "mute": False, "bypass": False} for i in range(13)},
    "deepfilternet": {}, "deesser": {"threshold": -30.0}, "delay": {"time-l": 3.0, "time-r": 7.0},
    "equalizer": BOOST, "exciter": {"amount": 6.0}, "expander": {"threshold": -20.0, "ratio": 4.0},
    "filter": {"frequency": 900.0, "type": "Low-pass", "slope": "x2"}, "gate": {"curve-threshold": -20.0},
    "harmonizer": {}, "limiter": {"threshold": -12.0}, "loudness": {"volume": -12.0}, "maximizer": {"threshold": -12.0},
    "midside_equalizer": {**{k: v for k, v in BOOST.items() if k not in ("left", "right")}, "mid": BOOST["left"],
                          "side": BOOST["right"]},
    "multiband_compressor": {f"band{i}": {"attack-threshold": -30.0, "ratio": 8.0} for i in range(8)},
    "multiband_gate": {f"band{i}": {"curve-threshold": -25.0, "reduction": -40.0} for i in range(8)},
    "multiband_limiter": {f"band{i}": {"threshold": -30.0} for i in range(8)}, "pitch": {"semitones": 3.0},
    "reverb": {"amount": 0.0}, "rnnoise": {}, "speex": {"enable-denoise": True}, "stereo_tools": {"stereo-base": 0.5},
    "voice_suppressor": {},
}


@test(modes=("single",), cases=tuple(EFFECTS))
def designs_match(t, name):
    """The single node gives the same samples as one node per effect."""
    effect = name.split(".")[1]
    signal = audio.padded(audio.rich(3))

    def result(mode):
        with t.session(mode) as s:
            begin(s, {"p": [(f"{effect}#0", EFFECTS[effect])]}, load="p")
            if s.missing_plugin():
                raise Skip("the plugin is not installed")
            out = s.capture(signal)
            s.stop()
        return out

    nodes, single = result("nodes"), result("single")
    changed = audio.difference_db(signal, nodes)
    d = audio.difference_db(nodes, single)
    t.note(f"changes the sound by {changed:.0f} dB, designs differ by {d:.0f} dB")
    check(changed > -100, "the effect did not change the sound, so this comparison proves nothing")
    if d > -90:  # the Multiband Gate has two results that differ by -95 dB
        # Some effects do not repeat themselves. For example when they have an
        # oscillator that is always running, or one of two results comes out by
        # chance. So the single node has to give exactly one of the results of
        # one node per effect, or not differ more than two runs of the latter.
        usual = -300.0

        for runs in range(30):  # the rarer result of Speex comes once in 12
            other = result("nodes")
            usual = max(usual, audio.difference_db(nodes, other))
            d = min(d, audio.difference_db(other, single))
            usual_is_enough = runs >= 2 and usual > -90 and d < usual + 10
            if d <= -90 or usual_is_enough:
                break

        t.note(f"not repeatable: one node per effect differs from itself by {usual:.0f} dB, best match {d:.0f} dB")
        check(d <= -90 or usual_is_enough, f"the designs differ by {d:.1f} dB, one node per effect by {usual:.1f} dB")


@test()
def order(t, name):
    """Effects run in series and in the order chosen by the user."""
    eq, comp = ("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)
    signal = audio.padded(audio.rich(3))
    with t.session() as s:
        begin(s, {"a": [eq, comp], "b": [comp, eq]}, load="a")
        first = s.capture(signal)
        s.load_preset("b")
        second = s.capture(signal)
        s.load_preset("a")
        again = s.capture(signal)
        s.stop()
    different, same = audio.difference_db(first, second), audio.difference_db(first, again)
    t.note(f"other order {different:.0f} dB, same order {same:.0f} dB")
    check(different > -30, "changing the order did not change the sound")
    check(same < -100, f"going back to the first order gives another sound: {same:.1f} dB")


@test()
def repeated_effect(t, name):
    """The same effect can be used more than once."""
    half = {**equalizer(a=(1000, 0)), "output-gain": -3.0}
    signal = audio.stereo(audio.tone(1000, 2, -20))
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", half), ("equalizer#1", half)]}, load="p")
        out = s.capture(audio.padded(signal))
        s.stop()
    change = audio.rms_db(audio.middle(out)) - audio.rms_db(audio.middle(signal))
    t.note(f"{change:.2f} dB")
    check(abs(change + 6) < 0.05, f"two times -3 dB gave {change:.2f} dB")


# Changes while there is sound


@test()
def reorder_while_playing(t, name):
    """Changing the pipeline does not stop the sound."""
    eq, comp = ("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)
    limit = 5 if t.mode == "single" else 250
    with t.session() as s:
        begin(s, {"a": [eq, comp], "b": [comp, eq]}, load="a")

        def change():
            time.sleep(2)
            s.load_preset("b")

        out = s.capture(audio.padded(audio.stereo(audio.tone(440, 6))), during=change)
        s.stop()
    gaps = audio.gaps_ms(out)
    t.note(f"gaps {gaps} ms")
    check(max(gaps, default=0) <= limit, f"silence of {max(gaps, default=0)} ms, the limit is {limit}")
    check(len(audio.trim(out)) > 5.5 * audio.RATE, "the sound did not continue until the end")


@test()
def bypass_while_playing(t, name):
    """Global bypass removes the effects, and they come back."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", {**equalizer(a=(440, 0)), "output-gain": -12.0})]}, load="p")

        def change():
            time.sleep(3)
            s.command("--bypass", "1")
            time.sleep(2.5)
            s.command("--bypass", "2")

        out = audio.trim(s.capture(audio.padded(audio.stereo(audio.tone(440, 8, -12))), during=change))
        s.stop()
    second = audio.RATE
    levels = [audio.rms_db(out[int(a * second):int((a + 0.5) * second)]) for a in (0.8, 4, 7.2)]
    t.note("levels " + ", ".join(f"{x:.1f}" for x in levels) + " dB")
    check(abs(levels[1] - levels[0] - 12) < 0.3, f"bypass did not remove the effect: {levels}")
    check(abs(levels[2] - levels[0]) < 0.3, f"the effect did not come back: {levels}")


@test()
def random_changes(t, name):
    """Many random pipeline changes while playing. No crash, and the right
    sound at the end. Repeat a failure with the same --seed."""
    rng = random.Random(t.seed)
    available = ["autogain", "compressor", "convolver", "crossfeed", "crosstalk_canceller", "crystalizer", "delay",
                 "equalizer", "expander", "filter", "gate", "limiter", "level_meter", "maximizer", "pitch", "rnnoise",
                 "speex", "voice_suppressor"]
    presets = {}
    for n in range(12):
        chosen = rng.sample(available, rng.randint(0, 6))
        presets[f"r{n}"] = [(f"{e}#0", EFFECTS.get(e, {})) for e in chosen]
    presets["last"] = [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)]
    signal = audio.padded(audio.rich(3))
    with t.session() as s:
        begin(s, presets, load="last")
        reference = s.capture(signal)
        player = s.play(audio.padded(np.tile(audio.rich(3), (12, 1))))
        steps = 0
        while player.poll() is None and steps < 40:
            action = rng.random()
            if action < 0.8:
                s.command("-l", f"r{rng.randrange(12)}")
            elif action < 0.9:
                s.command("--bypass", rng.choice("12"))
            else:
                s.set_clock(force_quantum=rng.choice((0, 256, 512, 2048)))
            time.sleep(rng.uniform(0.05, 0.8))
            s.check_alive()
            steps += 1
        player.terminate()
        s.set_clock(force_quantum=0)
        s.command("--bypass", "2")
        s.load_preset("last")
        time.sleep(1)
        d = audio.difference_db(reference, s.capture(signal))
        s.stop()
    t.note(f"{steps} changes, seed {t.seed}, final sound differs by {d:.0f} dB")
    check(d < -60, f"after the changes the same preset gives another sound: {d:.1f} dB")


@test(cases=("voice_suppressor", "expander", "level_meter"))
def remove_in_use(t, name):
    """An effect can be removed while it is processing audio. Its worker thread
    has to be stopped before its memory is released."""
    effect = name.split(".")[1]
    with t.session() as s:
        begin(s, {"with": [(f"{effect}#0", {})], "without": [("maximizer#0", {"threshold": -12.0})]}, load="without")
        player = s.play(np.tile(audio.rich(3), (12, 1)))
        time.sleep(1)
        rng = random.Random(t.seed)
        for _ in range(16):
            s.command("-l", "with")
            time.sleep(rng.uniform(0.1, 1.2))
            s.command("-l", "without")
            time.sleep(rng.uniform(0.02, 0.5))
            s.check_alive()
        player.terminate()
        s.stop()


# Formats


@test(cases=("44100", "48000", "96000"))
def source_rate(t, name):
    """The pitch is right whatever the sampling rate of the player is."""
    rate = int(name.split(".")[1])
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", equalizer(a=(100, 0)))]}, load="p")
        out = s.capture(audio.stereo(audio.tone(997, 3, rate=rate)), rate=rate)
        s.stop()
    f = audio.frequency(audio.middle(out)[:, 0])
    t.note(f"{f:.1f} Hz")
    check(abs(f - 997) < 1, f"997 Hz became {f:.1f} Hz")


@test()
def clock_changes_while_playing(t, name):
    """The block size and the sampling rate can change during playback."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)]}, load="p")

        def change():
            time.sleep(1.5)
            for values in ({"force_quantum": 256}, {"force_rate": 44100}, {"force_quantum": 2048}, {"force_rate": 0},
                           {"force_quantum": 0}):
                s.set_clock(**values)
                time.sleep(1.2)

        out = s.capture(audio.padded(audio.stereo(audio.tone(440, 9))), during=change)
        s.stop()
    gaps = audio.gaps_ms(out)
    t.note(f"gaps {gaps} ms")
    check(max(gaps, default=0) < 250, f"silence of {max(gaps, default=0)} ms")
    f = audio.frequency(audio.trim(out)[-2 * audio.RATE:, 0])
    check(abs(f - 440) < 1, f"wrong pitch after the changes: {f:.1f} Hz")


# Devices


@test()
def device_disappears(t, name):
    """The output device in use is removed and comes back, as an USB one does."""
    with t.session() as s:
        s.add_device("other")
        begin(s, {"p": [("equalizer#0", {**equalizer(a=(440, 0)), "output-gain": -12.0})]}, load="p")
        signal = audio.stereo(audio.tone(440, 2))
        player = s.play(np.tile(signal, (15, 1)))
        wait_for("sound", lambda: s.graph().reaches(SINK, "speakers"))
        s.remove_device("speakers")
        time.sleep(2)
        s.check_alive()
        s.add_device("speakers")
        wait_for("the pipeline to be linked again", lambda: s.graph().reaches(SINK, "speakers"), 15)
        player.terminate()
        time.sleep(1)
        out = audio.trim(s.capture(audio.padded(signal)))
        s.stop()
    # Only the end, because the recording can begin with the last block of the previous stream
    out = out[-int(1.3 * audio.RATE):-int(0.3 * audio.RATE)]
    change = audio.rms_db(out) - audio.rms_db(audio.middle(signal))
    t.note(f"{change:.1f} dB after coming back")
    check(abs(change + 12) < 0.3, f"the effects are not applied after the device is back: {change:.1f} dB")


@test()
def default_device_changes(t, name):
    """When following the default device the sound moves to the new one."""
    with t.session() as s:
        s.add_device("headphones")
        begin(s, StreamOutputs={"useDefaultOutputDevice": True})
        s.set_default("sink", "speakers")
        player = s.play(np.tile(audio.stereo(audio.tone(440, 2)), (10, 1)))
        wait_for("sound in the first device", lambda: s.graph().reaches(SINK, "speakers"))
        s.set_default("sink", "headphones")
        wait_for("sound in the new device", lambda: s.graph().reaches(SINK, "headphones"))
        check(not s.graph().reaches(SINK, "speakers"), "the old device still gets sound")
        check(s.graph().targets_of("test_player") == [SINK], "the player was moved away from Easy Effects")
        player.terminate()
        s.stop()


@test()
def idle(t, name):
    """Devices can sleep when nothing plays, and old audio is not repeated."""
    with t.session() as s:
        begin(s, {"p": [("delay#0", {"time-l": 400.0, "time-r": 400.0, "wet-l": 0.0, "wet-r": 0.0, "dry-l": -80.01,
                                     "dry-r": -80.01})]},
              load="p", EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        s.capture(audio.stereo(audio.tone(440, 1.5)))
        wait_for("the sound card to sleep", lambda: s.graph().node("speakers")["state"] == "suspended", 25)
        out = s.capture(audio.stereo(audio.tone(1500, 2)))
        s.stop()
    sound = audio.trim(out)
    old = sound[:audio.RATE // 4]
    f = audio.frequency(old[:, 0])
    t.note(f"first sound after resuming: {f:.0f} Hz")
    check(abs(f - 1500) < 10, f"old audio at {f:.0f} Hz was played after resuming")


@test()
def pipewire_restart(t, name):
    """The sound server is restarted. Easy Effects may end, but must not crash
    or hang, and must work when it is started again."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST)]}, load="p")
        s.wireplumber.terminate()
        s.pipewire.terminate()
        s.pipewire.wait(5)
        time.sleep(2)
        code = s.app.poll()
        t.note("it ended by itself" if code is not None else "it kept running")
        check(code is None or code >= 0, f"it crashed with signal {-(code or 0)}")
        if code is None:
            s.command("-q", check=False)
            try:
                s.app.wait(15)
            except subprocess.TimeoutExpired:
                check(False, "it does not quit after the sound server is gone")
            check(s.app.returncode >= 0, f"it crashed with signal {-s.app.returncode} when quitting")
        s.start_pipewire()
        s.add_device("speakers")
        s.start()
        check(audio.rms_db(s.capture(audio.stereo(audio.tone(440, 2)))) > -40, "no sound after the restart")
        s.stop()


# Input


def begin_input(s, enabled, **more):
    s.add_device("speakers")
    s.add_device("mic", "Audio/Source/Virtual")
    s.set_default("source", "mic")
    s.write_settings(StreamOutputs=OUTPUT, StreamInputs={"plugins": "equalizer#0", **more},
                     EffectsPipelines={"enableInputPipeline": enabled})
    s.start()


@test()
def input_enabled(t, name):
    """A recording application gets the processed microphone."""
    with t.session() as s:
        begin_input(s, True)
        with s.record("mic", monitor=False):
            wait_for("the recorder to use our source",
                     lambda: s.graph().sources_of("test_recorder") == [SOURCE])
            wait_for("the microphone to be processed", lambda: s.graph().reaches("mic", SOURCE))
        s.stop()


@test()
def input_disabled(t, name):
    """With the input pipeline disabled nothing of ours reads a microphone."""
    with t.session() as s:
        begin_input(s, False)

        def untouched(when):
            g = s.graph()
            ours = [n for n in g.targets_of("mic") if n != "test_recorder"]
            check(not ours, f"{when}: {ours} are reading the microphone")
            check(SOURCE not in g.nodes, f"{when}: the virtual source exists but it is not needed")

        untouched("at startup")
        with s.record("mic", monitor=False):
            check(s.graph().sources_of("test_recorder") == ["mic"], "the recorder was moved")
            untouched("while recording")
            s.command("--bypass", "1")
            s.command("--bypass", "2")
            time.sleep(1.5)
            untouched("after changing bypass")
            s.command("--microphone-monitoring", "1")
            time.sleep(1.5)
            untouched("with monitoring enabled")
        s.add_device("mic2", "Audio/Source/Virtual")
        s.set_default("source", "mic2")
        time.sleep(1.5)
        check(not s.graph().targets_of("mic2"), "the new microphone is being read")
        s.stop()


@test()
def audio_sharing(t, name):
    """Sharing the desktop audio creates the virtual source only while it is on."""
    with t.session() as s:
        begin(s)
        player = s.play(np.tile(audio.stereo(audio.tone(440, 2)), (12, 1)))
        wait_for("the player", lambda: s.graph().targets_of("test_player") == [SINK])
        for _ in range(2):
            s.command("--audio-sharing", "1")
            wait_for("the virtual source", lambda: s.graph().reaches(SINK, SOURCE))
            with s.record(SOURCE, monitor=False) as r:
                time.sleep(1.5)
            check(audio.rms_db(r.samples) > -30, "the shared audio is silent")
            s.command("--audio-sharing", "2")
            wait_for("the virtual source to be removed", lambda: SOURCE not in s.graph().nodes)
            check(s.graph().targets_of("test_player") == [SINK], "the player was disconnected")
        player.terminate()
        s.stop()


@test()
def session_manager_restart(t, name):
    """When WirePlumber is restarted, or shows up late, players still go through Easy Effects."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST)]}, load="p")
        for n in range(3):
            s.restart_session_manager(pause=0.2 * n)
            player = s.play(np.tile(audio.stereo(audio.tone(440, 2, -20)), (10, 1)), name=f"player{n}")
            wait_for(f"player {n + 1} to reach the device", lambda: s.graph().reaches(f"player{n}", "speakers"))
            check(s.graph().targets_of(f"player{n}") == [SINK], "the player was not sent to our sink")
            player.terminate()
        change = audio.rms_db(audio.middle(s.capture(audio.padded(audio.stereo(audio.tone(100, 2, -40)))))) + 43
        check(change > 10, f"the effects are not in use: {change:.1f} dB")
        s.stop()


@test(cases=("1", "2", "3"))
def session_manager_answers(t, name):
    """The session manager configures our sink while we are asking it for the metadata. PipeWire stops reading what a
    program sends while it waits for another one, so they could wait for each other forever. It happened once in 35."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST)]}, load="p")
        for n in range(40):
            s.restart_session_manager()
            s.run("pw-metadata")
            s.check_alive()
        player = s.play(audio.stereo(audio.tone(440, 5, -20)))
        wait_for("a player to reach the device", lambda: s.graph().reaches("test_player", "speakers"))
        player.terminate()
        s.stop()


@test()
def ready_quickly(t, name):
    """The sink can be used soon after the start, also without a session manager."""
    with t.session() as s:
        s.add_device("speakers")
        s.write_settings(StreamOutputs=OUTPUT, EffectsPipelines=NO_INPUT)
        # Without a session manager only our own node can have ports
        for manager in (True, False) if t.mode == "single" else (True,):
            if not manager:
                s.stop_session_manager()
            s.start(wait=False)
            wait_for("the sink", lambda: SINK in s.graph().nodes, 30, 0.02)
            start = time.monotonic()
            wait_for("its ports", lambda: len(s.graph().ports(SINK)) >= 4, 10, 0.02)
            seconds = time.monotonic() - start
            t.note(f"{seconds:.2f} s {'with' if manager else 'without'} WirePlumber")
            check(seconds < (0.6 if manager else 5), f"the ports took {seconds:.1f} s")
            s.stop()


@test()
def other_streams_survive(t, name):
    """Unlinking the effects when nothing is playing does not touch the streams of other applications."""
    lost = total = unlinked = 0
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("limiter#0", {}), ("gate#0", {}), ("delay#0", {})]}, load="p",
              EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        count = lambda: s.log().count("Unlinking our filters")
        for n in range(16):
            before = count()
            s.play(audio.stereo(audio.tone(440, 0.3, -20)), wait=True)
            # The effects are unlinked about 0.6 s after the player is gone. Many recorders connect around that time.
            time.sleep(0.4)
            streams = {}
            for i in range(10):
                recorder = f"recorder{n}_{i}"
                streams[recorder] = s.spawn(["pw-record", "--target", "speakers", "-P",
                                             "{ node.name=%s stream.capture.sink=true }" % recorder, "/dev/null"],
                                            "recorders")
                time.sleep(0.03)
            time.sleep(0.9)
            unlinked += count() > before
            g = s.graph()
            lost += sum(not g.sources_of(x) for x in streams)
            total += len(streams)
            for p in streams.values():
                p.kill()
        t.note(f"{lost} of {total} lost while unlinking {unlinked} times")
        check(unlinked > 8, f"the effects were unlinked only {unlinked} times")
        check(not lost, f"{lost} of {total} recorders were disconnected")
        s.stop()


# Effects that listen to a second signal


def every_band(**parameters):
    return {f"band{i}": parameters for i in range(8)}


# effect: (parameters, True when the second signal turns the volume down)
SIDECHAINS = {
    "compressor": ({"threshold": -40.0, "ratio": 10.0, "attack": 5.0, "release": 50.0,
                    "sidechain": {"type": "External"}}, True),
    "expander": ({"threshold": -20.0, "ratio": 10.0, "attack": 5.0, "release": 50.0,
                  "sidechain": {"type": "External"}}, False),
    "gate": ({"curve-threshold": -20.0, "reduction": -40.0, "attack": 5.0, "release": 50.0,
              "sidechain": {"type": "External"}}, False),
    "limiter": ({"threshold": -30.0, "gain-boost": False, "alr": False, "sidechain-type": "External"}, True),
    "multiband_compressor": (every_band(**{"attack-threshold": -40.0, "ratio": 10.0, "sidechain-type": "External"}),
                             True),
    "multiband_gate": (every_band(**{"curve-threshold": -20.0, "reduction": -40.0, "sidechain-type": "External"}),
                       False),
    "multiband_limiter": ({"sidechain-source": "External", "gain-boost": False, "threshold": -30.0,
                           **every_band(**{"threshold": -30.0, "gain-boost": False})}, True),
}


def key_effect(s, device="key"):
    """Play a steady tone while another one starts and stops in the device that controls the effect. Return how
    much the volume changes, in dB."""
    key = np.concatenate([np.zeros(int(2.5 * audio.RATE)), audio.tone(440, 2.5, -6)])
    out = s.capture(audio.padded(audio.stereo(audio.tone(440, 4, -20))),
                    during=lambda: s.play(audio.stereo(key), target=device, name="key_player"))
    level = lambda a, b: audio.rms_db(out[int(a * audio.RATE):int(b * audio.RATE)])
    # The recording starts a bit before the player. A closed gate still lets a bit of the tone through.
    start = np.flatnonzero(np.abs(out).max(1) > 2e-5)
    check(len(start), "no sound reached the output device")
    start = start[0] / audio.RATE
    return level(start + 2.3, start + 3.3) - level(start + 0.4, start + 1.0)


@test(cases=tuple(SIDECHAINS))
def sidechain(t, name):
    """An effect with an external sidechain is controlled by the sound of another device."""
    effect = name.split(".")[1]
    parameters, ducks = SIDECHAINS[effect]
    with t.session() as s:
        s.add_device("key")
        begin(s, {"p": [(f"{effect}#0", parameters)]}, load="p")
        if s.missing_plugin():
            raise Skip("the plugin is not installed")
        s.set_property(f"{effect}#0", "sidechainInputDevice", "key")
        wait_for("the sidechain to be linked", lambda: s.graph().targets_of("key"))
        change = key_effect(s)
        t.note(f"{change:+.1f} dB")
        check(change < -10 if ducks else change > 10, f"the other device changed the volume by {change:.1f} dB")
        s.stop()


@test()
def sidechain_life(t, name):
    """Sidechains are linked only while they are in use, each one to its own device."""
    duck, opens = SIDECHAINS["compressor"][0], SIDECHAINS["gate"][0]
    ours = lambda device: [x for x in s.graph().targets_of(device) if x.startswith(("ee_", "easyeffects"))]
    with t.session() as s:
        s.add_device("key")
        s.add_device("other")
        begin(s, {"two": [("compressor#0", duck), ("gate#0", opens)], "one": [("compressor#0", duck)],
                  "none": [("equalizer#0", BOOST)]}, load="two",
              # Nothing plays in some of the steps, and on a slow computer the effects would be released meanwhile
              EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 600})
        s.set_property("compressor#0", "sidechainInputDevice", "key")
        s.set_property("gate#0", "sidechainInputDevice", "other")
        wait_for("both sidechains", lambda: ours("key") and ours("other"))

        # The gate listens to a silent device. So it stays closed no matter what the other device plays.
        out = s.capture(audio.padded(audio.stereo(audio.tone(440, 2, -20))),
                        during=lambda: s.play(audio.stereo(audio.tone(440, 3, -6)), target="key", name="key_player"))
        level = audio.rms_db(out[len(out) // 3:len(out) // 2])
        check(level < -55, f"the gate was opened by the device of the compressor: {level:.0f} dB")

        s.load_preset("one")
        wait_for("the sidechain of the gate to be released", lambda: not ours("other"))
        change = key_effect(s)
        check(change < -10, f"the remaining sidechain does not work: {change:.1f} dB")

        s.command("--bypass", "1")
        wait_for("bypass to release the sidechain", lambda: not ours("key"))
        s.command("--bypass", "2")
        wait_for("the sidechain to return after bypass", lambda: ours("key"))

        s.set_property("compressor#0", "sidechainType", 0)
        wait_for("the internal sidechain to release the device", lambda: not ours("key"))
        s.set_property("compressor#0", "sidechainType", 2)
        wait_for("the sidechain to return", lambda: ours("key"))
        change = key_effect(s)
        check(change < -10, f"the sidechain does not work after linking it again: {change:.1f} dB")

        s.load_preset("none")
        wait_for("everything to be released", lambda: not ours("key") and not ours("other"))
        s.stop()


@test(cases=("stereo", "mono", "surround", "unknown"))
def sidechain_players(t, name):
    """Players are linked to the inputs meant for them and never to a sidechain."""
    kind = name.split(".")[1]
    channels = {"stereo": 2, "mono": 1, "surround": 6, "unknown": 2}[kind]
    options = ("--channel-map", "AUX0,AUX1") if kind == "unknown" else ()
    with t.session() as s:
        s.add_device("key")
        begin(s, {"p": [("compressor#0", SIDECHAINS["compressor"][0])]}, load="p")
        s.set_property("compressor#0", "sidechainInputDevice", "key")
        wait_for("the sidechain to be linked", lambda: s.graph().targets_of("key"))
        signal = np.tile(audio.tone(440, 6, -20)[:, None], (1, channels))
        player = s.play(signal, options=options)
        links = wait_for("the player to be linked",
                         lambda: [x for x in s.graph().port_links if x[0] == "test_player"])
        time.sleep(0.5)
        links = [x for x in s.graph().port_links if x[0] == "test_player"]
        check({x[3] for x in links} == {"playback_FL", "playback_FR"}, f"wrong links: {links}")
        player.terminate()
        s.stop()


@test()
def sidechain_while_playing(t, name):
    """Turning a sidechain on and off does not interrupt the sound."""
    with t.session() as s:
        begin(s, {"p": [("compressor#0", {**SIDECHAINS["compressor"][0], "sidechain": {"type": "Feed-forward"}})]},
              load="p")
        # Linked devices share a clock. PipeWire takes it from the oldest one, and loses a block of audio when it has
        # to change it, even without Easy Effects. So this device has to be created after the speakers.
        s.add_device("key")
        s.set_property("compressor#0", "sidechainInputDevice", "key")

        def change():
            time.sleep(2)
            for value in (2, 0, 2, 0, 2):
                s.set_property("compressor#0", "sidechainType", value)
                time.sleep(0.6)

        out = s.capture(audio.padded(audio.stereo(audio.tone(440, 7, -20))), during=change)
        gaps = audio.gaps_ms(out)
        t.note(f"gaps: {gaps}")
        check(not gaps, f"the sound was interrupted: {gaps} ms")
        s.stop()


@test(cases=("output", "input"))
def echo_canceller(t, name):
    """What the speakers play is removed from the signal."""
    kind = name.split(".")[1]
    off = {"enable": False}
    effects = [("delay#0", {"mode-l": "Time", "mode-r": "Time", "time-l": 80.0, "time-r": 80.0, "dry-l": -80.01,
                            "dry-r": -80.01, "wet-l": 0.0, "wet-r": 0.0}),
               ("echo_canceller#0", {"echo-canceller": {"enable": True, "automatic-gain-control": False},
                                     "noise-suppression": off, "high-pass": off})]
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("mic", "Audio/Source/Virtual")
        s.add_device("voice")
        s.set_default("source", "mic")
        s.write_preset("p", effects, kind)
        s.write_settings(StreamOutputs={**OUTPUT, "linkToVirtualSource": kind == "output"},
                         EffectsPipelines={"enableInputPipeline": kind == "input"})
        s.start()
        s.load_preset("p", kind)
        # The same sound goes to the speakers and, as an echo, to the signal being processed
        entry = f"{SINK}:playback_" if kind == "output" else "mic:input_"
        for c in ("FL", "FR"):
            s.run("pw-link", f"voice:monitor_{c}", f"speakers:playback_{c}")
            s.run("pw-link", f"voice:monitor_{c}", entry + c)
        # Like speech: bursts of noise. Steady sounds are kept by the echo canceller.
        rng = np.random.default_rng(3)
        clock = audio.seconds(9)
        signal = audio.stereo(rng.standard_normal(len(clock)) * (0.006 + 0.06 * (np.sin(2 * np.pi * 2.1 * clock) > 0)))
        with s.record(SOURCE, monitor=False) as r:
            if kind == "input":
                wait_for("the microphone to be processed", lambda: s.graph().reaches("mic", SOURCE))
            s.play(signal, target="voice", wait=True)
        out = audio.trim(r.samples)
        check(len(out) > 1000, "the processed signal is silent")
        level = lambda x: audio.rms_db(x[5 * audio.RATE:8 * audio.RATE])
        change = level(r.samples[len(r.samples) - len(signal):]) - level(signal)
        t.note(f"echo {change:.1f} dB")
        check(change < -15, f"the echo changed only by {change:.1f} dB")
        s.stop()


@test(cases=("1", "2", "3", "4"))
def bad_samples(t, name):
    """Broken samples sent by an application do not ruin the sound that comes after them."""
    # Each case checks some of the effects. So they can run at the same time.
    effects = [e for e in EFFECTS if e not in ("convolver", "deepfilternet", "harmonizer")][int(name[-1]) - 1::4]
    failed = []
    with t.session() as s:
        begin(s, {e: [(f"{e}#0", EFFECTS[e])] for e in effects})
        # The voice suppressor removes what is equal in both channels
        good = audio.stereo(audio.tone(440, 1.2, -8), audio.tone(620, 1.2, -8))
        bad = good[:audio.RATE // 4].copy()
        for i, value in enumerate((np.nan, np.inf, -np.inf, 1e30)):
            bad[2000 + 2000 * i:2100 + 2000 * i] = value
        for e in effects:
            s.load_preset(e)
            s.play(bad, wait=True)
            level = audio.rms_db(audio.trim(np.nan_to_num(s.capture(audio.padded(good, 0.4, 0.2)), posinf=0, neginf=0)))
            if not -60 < level < 30:  # some of them make it louder
                failed.append(f"{e} ({level:.0f} dB)")
        s.stop()
    check(not failed, f"no good sound after the broken samples: {', '.join(failed)}")


@test()
def speech_processor_overload(t, name):
    """A sound above the full scale is limited by the Speech Processor. It must not wrap around."""
    x = audio.stereo(audio.tone(440, 2, 2))  # 2 dB above the maximum
    # The rest of its functions are off by default. So the sound should be the same but limited.
    out = audio.middle(measured(t, "speex", {"enable-denoise": False, "enable-agc": False, "enable-dereverb": False}, x))
    jump = np.abs(np.diff(out[:, 0])).max()
    t.note(f"largest step between samples {jump:.2f}")
    check(jump < 0.3, f"there are clicks: the signal jumps by {jump:.2f}")


@test(cases=("1", "2", "3", "4"))
def continuous(t, name):
    """Effects that work with blocks of their own size do not interrupt the sound when it starts."""
    effects = [e for e in [*EFFECTS, "echo_canceller"] if e not in ("deepfilternet", "harmonizer", "convolver")]
    failed = []
    with t.session() as s:
        effects = effects[int(name[-1]) - 1::4]
        begin(s, {"none": [], **{e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects}})
        s.set_clock(force_quantum=1024)

        def silences(e):
            s.load_preset("none")
            s.load_preset(e)
            out = s.capture(audio.padded(audio.rich(1), 0.3, 0.2))
            out = out[np.abs(out).max(1).cumsum() > 0]
            if e == "pitch":
                # It moves small pieces of the sound, also into the silence before and after it
                out = out[audio.RATE // 20:int(0.95 * audio.RATE)]
            return audio.gaps_ms(out, 1e-12, 0.4)

        for e in effects:
            # Without real-time priority PipeWire itself loses a block now and then: 2 of 212 times without us, at any
            # moment. The silence of an effect that starts is there every time.
            gaps = [silences(e)]
            while gaps[-1] and len(gaps) < 3:
                gaps.append(silences(e))
            if gaps[-1]:
                failed.append(f"{e} {gaps}")
            elif len(gaps) > 1:
                t.note(f"{e}: only sometimes {gaps[0]}")
        s.stop()
    check(not failed, f"silences in ms: {'; '.join(failed)}")


@test()
def fft_planner(t, name):
    """Effects and plugins that use the same FFT library can be created and removed at the same time."""
    several = [(f"{e}#{i}", EFFECTS[e]) for i in range(3) for e in ("autotune", "crystalizer", "voice_suppressor")]
    with t.session() as s:
        begin(s, {"several": several, "none": []})
        player = s.play(np.tile(audio.rich(5), (12, 1)))
        for n in range(50):
            s.ask(f"load_preset:output:{('several', 'none')[n % 2]}\n", reply=False)
            time.sleep(0.25)
            s.check_alive()
        player.terminate()
        s.stop()


@test()
def memory(t, name):
    """Memory does not grow while effects are created and removed. Use --minutes for a long run."""
    if has_memory_checker(t.binary):
        raise Skip("the memory checker keeps the memory that is released")
    rng = random.Random(t.seed)
    available = [e for e in EFFECTS if e not in ("convolver", "deepfilternet", "harmonizer")]
    presets = {f"m{n}": [(f"{e}#0", EFFECTS[e]) for e in available[n::6]] for n in range(6)}
    with t.session() as s:
        begin(s, presets)
        sound = s.root / "long.wav"
        audio.write(sound, audio.rich(20))

        def used():
            text = Path(f"/proc/{s.app_pid()}/status").read_text()
            return int(re.search(r"RssAnon:\s+(\d+)", text)[1]) / 1024

        def work(seconds):
            end, loads, player, samples = time.monotonic() + seconds, 0, None, []
            while time.monotonic() < end:
                if player is None or player.poll() is not None:
                    player = s.spawn(["pw-play", "--target", SINK, str(sound)], "test_player")
                s.command("-l", f"m{loads % 6}")
                time.sleep(rng.uniform(0.1, 0.4))
                s.check_alive()
                samples.append(used())
                loads += 1
            player.terminate()
            return samples

        work(12)  # plugins and caches are loaded only once
        samples = work(60 * t.minutes)
        # It goes up and down a lot, depending on the effects in use. A leak raises the lowest values. In the first
        # two minutes the memory allocator also keeps up to 40 MB more, and then it stops growing.
        loads, third = len(samples), len(samples) // 3
        before = min(samples[:third])
        growth = min(samples[-third:]) - before
        t.note(f"{before:.0f} MB, {growth:+.1f} MB after {loads} presets")
        check(growth < 45 + 0.05 * loads, f"the memory grew {growth:.0f} MB in {loads} presets")
        s.stop()


# Presets and commands


def last_preset(s, kind="output"):
    return s.ask(f"get_last_loaded_preset:{kind}\n")


@test()
def autoload(t, name):
    """Each device gets the preset chosen for it, and the others the fallback one."""
    presets = {n: [("equalizer#0", {**equalizer(a=(1000, 0)), "output-gain": g})]
               for n, g in (("for speakers", -6.0), ("for headphones", -12.0), ("fallback", -3.0))}
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("headphones")
        s.add_device("other")
        s.set_default("sink", "speakers")
        for preset, effects in presets.items():
            s.write_preset(preset, effects)
        s.write_autoload("speakers", "for speakers")
        s.write_autoload("headphones", "for headphones")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, EffectsPipelines=NO_INPUT,
                         Window={"outputAutoloadingUsesFallback": True, "outputAutoloadingFallbackPreset": "fallback"})
        s.start()
        for device, expected in (("headphones", "for headphones"), ("speakers", "for speakers"),
                                 ("other", "fallback"), ("speakers", "for speakers")):
            s.set_default("sink", device)
            wait_for(f"the preset of {device}", lambda: last_preset(s) == expected)
        s.stop()


@test()
def local_server(t, name):
    """Other applications can read and change everything the socket offers."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("limiter#0", {"threshold": -7.0})]}, load="p")
        check(last_preset(s) == "p", "wrong name of the last preset")
        check(last_preset(s, "input") == "", "there is no input preset")

        for command in ("global_bypass", "audio_sharing", "microphone_monitoring"):
            get = lambda: s.ask(f"get_{command}\n")
            check(get() == "2", f"{command} should be off")
            s.ask(f"toggle_{command}\n", reply=False)
            wait_for(f"{command} on", lambda: get() == "1")
            s.ask(f"toggle_{command}\n", reply=False)
            wait_for(f"{command} off", lambda: get() == "2")
            if command != "global_bypass":
                s.ask(f"{command}:1\n", reply=False)
                wait_for(f"{command} on", lambda: get() == "1")
                s.ask(f"{command}:0\n", reply=False)
                wait_for(f"{command} off", lambda: get() == "2")

        check(float(s.get_property("limiter#0", "threshold")) == -7, "the threshold of the limiter is wrong")
        for effect, control, value in (("limiter#0", "threshold", "-9.5"), ("limiter#0", "alr", "true"),
                                       ("limiter#0", "sidechainInputDevice", "a name: with symbols"),
                                       ("equalizer#0:left", "band0Gain", "4"), ("equalizer#0", "numBands", "3")):
            s.set_property(effect, control, value)
            wait_for(f"{control} to change", lambda: s.get_property(effect, control) == value, 5)

        for question, answer in (("get_property:output:gate:0:bypass\n", "error_plugin_not_found"),
                                 ("get_property:output:limiter:0:nothing\n", "error_property_not_found"),
                                 ("get_property:output:limiter:0:left:bypass\n",
                                  "error_channel_only_valid_for_equalizer")):
            check(s.ask(question) == answer, f"{question.strip()} gives {s.ask(question)}")
        s.stop()


@test()
def local_server_nonsense(t, name):
    """Broken messages do not hurt."""
    rng = random.Random(t.seed)
    with t.session() as s:
        begin(s, {"p": [("limiter#0", {"threshold": -7.0})]}, load="p")
        messages = [b"", b"\n", b"\0\0\n", b"x" * 5000, b"set_property" + b":" * 3000 + b"\n",
                    b"set_property:output:limiter:0:threshold:nan\n",
                    b"set_property:output:limiter:0:inputGain:inf\n", b"set_property:output:limiter:0:threshold:\n",
                    b"set_property:output:limiter:0:threshold:abc\n", b"set_property:output:limiter:0:mode:9999\n",
                    b"set_property:output:limiter:0:mode:99999999999999999999\n",
                    b"set_property:output:limiter:99999999999999999999:mode:1\n", b"set_property:side:limiter:0:mode:1\n",
                    b"load_preset\n", b"load_preset:output:missing\n", b"load_preset:output:../../../etc/passwd\n",
                    b"audio_sharing:7\n", b"global_bypass:\n", b"get_property:output:\n"]
        messages += [bytes(rng.randrange(256) for _ in range(rng.randrange(2000))) for _ in range(20)]
        for m in messages:
            s.ask(m, reply=False)
        s.check_alive()
        check(last_preset(s) == "p", "the server does not answer anymore")
        check(audio.rms_db(s.capture(audio.padded(audio.stereo(audio.tone(440, 1, -20))))) > -40, "there is no sound")
        s.stop()


@test()
def command_line(t, name):
    """What the command line prints and returns."""
    with t.session() as s:
        s.write_preset("in", [], "input")
        begin(s, {"one": [], "two": [("equalizer#0", BOOST)]}, load="two")
        out = s.command("-p").stdout
        for preset in ("one", "two", "in"):
            check(re.search(rf"^\d+\t{preset}$", out, re.M), f"{preset} is not listed: {out}")
        wait_for("the last presets", lambda: "two" in s.command("-s").stdout, 5)
        for arguments in (("-a", "x"), ("-b", "7"), ("-l", "missing"), ("--audio-sharing", "x"), ("--microphone-monitoring", "x")):
            r = s.command(*arguments, check=False)
            check(r.returncode != 0 and r.stdout.strip(), f"{arguments} is not refused")
        for option, get in (("--bypass-toggle", "--bypass"), ("--audio-sharing-toggle", "--audio-sharing"),
                            ("--microphone-monitoring-toggle", "--microphone-monitoring")):
            state = lambda: s.command(get, "3").stdout.strip()
            wait_for(f"{get} to be off", lambda: state() == "2", 5)
            s.command(option)
            wait_for(f"{option} to turn it on", lambda: state() == "1", 5)
            s.command(option)
            wait_for(f"{option} to turn it off", lambda: state() == "2", 5)
        s.stop()


BROKEN_PRESETS = {
    "empty": "", "text": "hello", "list": "[1, 2]", "half": '{"output": {"blocklist": [], "plugins_order": ["equal',
    "null": '{"output": null}', "no order": '{"output": {"blocklist": []}}',
    "wrong order": '{"output": {"blocklist": [], "plugins_order": {"a": 1}}}',
    "wrong blocklist": '{"output": {"blocklist": 7, "plugins_order": []}}',
    "missing effect": '{"output": {"blocklist": [], "plugins_order": ["limiter#0"]}}',
    "unknown effect": '{"output": {"blocklist": [], "plugins_order": ["nothing#0", "limiterx#0", "limiter"]}}',
    "wrong types": json.dumps({"output": {"blocklist": [], "plugins_order": ["limiter#0"], "limiter#0": {
        "threshold": "loud", "bypass": [], "mode": 5, "input-gain": None}}}),
    "huge numbers": json.dumps({"output": {"blocklist": [], "plugins_order": ["limiter#0"], "limiter#0": {
        "threshold": 1e300, "input-gain": -1e300, "lookahead": 1e99}}}),
    "same effect twice": json.dumps({"output": {"blocklist": [], "plugins_order": ["limiter#0", "limiter#0"],
                                                "limiter#0": {"threshold": -3.0}}}),
    "binary": "\x00\x01\x02\x7f" * 100,
}


@test()
def broken_presets(t, name):
    """A damaged preset file is refused without losing the sound."""
    with t.session() as s:
        begin(s, {"good": [("equalizer#0", {**equalizer(a=(1000, 0)), "output-gain": -6.0})]})
        for preset, text in BROKEN_PRESETS.items():
            (s.root / f"data/easyeffects/output/{preset}.json").write_text(text)
        for preset in BROKEN_PRESETS:
            s.command("-l", preset, check=False)
            time.sleep(0.3)
            if s.app.poll() is not None:
                t.note(f"after loading '{preset}'")
            s.check_alive()
        s.command("-l", "good")
        wait_for("the good preset", lambda: last_preset(s) == "good")
        time.sleep(0.7)
        signal = audio.stereo(audio.tone(1000, 2, -20))
        change = audio.rms_db(audio.middle(s.capture(audio.padded(signal)))) - audio.rms_db(audio.middle(signal))
        check(abs(change + 6) < 0.1, f"the good preset does not work after the broken ones: {change:.2f} dB")
        s.stop()


@test()
def blocklist(t, name):
    """Applications in the list of excluded ones, and ignored devices, are left alone."""
    with t.session() as s:
        begin(s, StreamOutputs={**OUTPUT, "blocklist": "private_player"})
        s.set_default("sink", "speakers")
        silence = np.zeros((audio.RATE * 20, 2))
        free = ("-P", "{ node.name=%s }")
        for player, expected in (("test_player", SINK), ("private_player", "speakers")):
            # Without a target the application goes to where Easy Effects or the session manager want
            path = s.root / f"{player}.wav"
            audio.write(path, silence)
            p = s.spawn(["pw-play", free[0], free[1] % player, str(path)], player)
            wait_for(f"{player} to be linked to {expected}", lambda: s.graph().targets_of(player) == [expected])
            time.sleep(0.5)
            check(s.graph().targets_of(player) == [expected], f"{player} was moved")
            p.terminate()
        s.stop()


@test()
def microphone_monitoring(t, name):
    """The user hears the processed microphone only while it is enabled."""
    with t.session() as s:
        s.write_preset("p", [("equalizer#0", BOOST)], "input")
        begin_input(s, True)
        s.load_preset("p", "input")
        for _ in range(2):
            s.command("--microphone-monitoring", "1")
            wait_for("the microphone in the speakers", lambda: s.graph().reaches("mic", "speakers"))
            s.command("--microphone-monitoring", "2")
            wait_for("silence", lambda: not s.graph().reaches("mic", "speakers"))
        s.stop()


@test()
def input_sound(t, name):
    """Applications record the microphone changed by the input effects."""
    with t.session() as s:
        s.write_preset("p", [("equalizer#0", {**equalizer(a=(1000, 0)), "output-gain": -6.0})], "input")
        s.add_device("voice")
        begin_input(s, True)
        s.load_preset("p", "input")
        for c in ("FL", "FR"):
            s.run("pw-link", f"voice:monitor_{c}", f"mic:input_{c}")
        signal = audio.rich(3)
        with s.record(SOURCE, monitor=False) as r:
            wait_for("the microphone to be processed", lambda: s.graph().reaches("mic", SOURCE))
            s.play(audio.padded(signal), target="voice", wait=True)
        d = audio.difference_db(audio.padded(signal) * 10 ** (-6 / 20), r.samples)
        t.note(f"difference {d:.0f} dB")
        check(d < -60, f"the recording is not the microphone at -6 dB: {d:.1f} dB")
        s.stop()


@test(cases=("mono", "other_rate", "four_channels", "three_channels", "missing", "damaged"))
def impulse(t, name):
    """The convolver reads every kind of file, and refuses the broken ones."""
    kind = name.split(".")[1]
    parameters = {"kernel-name": "ir", "autogain": False, "ir-width": 100, "dry": -100.0, "wet": 0.0}
    x = audio.padded(audio.rich(2))
    with t.session() as s:
        if kind == "mono":
            ir = np.zeros((2400, 1))
            ir[0], ir[1200] = 0.5, 0.25
        elif kind == "four_channels":  # left to left, left to right, right to left, right to right
            ir = np.zeros((2400, 4))
            ir[0] = 0.5, 0.25, 0.125, 0.5
        elif kind == "three_channels":  # nobody knows what they are for
            ir = np.zeros((2400, 3))
            ir[0] = 0.5
        else:
            ir = np.zeros((2400, 2))
            ir[0] = 0.5
        if kind != "missing":
            s.write_impulse("ir", ir, 96000 if kind == "other_rate" else audio.RATE)
        if kind == "damaged":
            path = s.root / "data/easyeffects/irs/ir.irs"
            path.write_bytes(path.read_bytes()[:30])
        begin(s, {"p": [("convolver#0", parameters)]}, load="p")
        out = s.capture(x)
        s.stop()
    y = 0.5 * x
    if kind == "mono":
        y[1200:] += 0.25 * x[:-1200]
    elif kind == "four_channels":
        y = np.stack([0.5 * x[:, 0] + 0.125 * x[:, 1], 0.25 * x[:, 0] + 0.5 * x[:, 1]], 1)
    elif kind in ("missing", "damaged", "three_channels"):
        check(not len(audio.trim(out)) or audio.difference_db(x, out) < -60, "without a kernel the sound is changed")
        return
    elif kind == "other_rate":
        gain = audio.rms_db(audio.middle(out)) - audio.rms_db(audio.middle(y))
        t.note(f"volume {gain:+.1f} dB")
        check(abs(gain) < 0.5, f"the sampling rate of the file changes the volume by {gain:.1f} dB")
    d = audio.difference_db(y, out)
    t.note(f"difference from the calculated result {d:.0f} dB")
    check(d < (-25 if kind == "other_rate" else -60), f"the convolution is wrong: {d:.1f} dB")


# Interface


class Interface:
    """Finds controls through the accessibility tree and clicks them."""

    def __init__(self, session):
        try:
            import gi  # noqa: F401
        except ImportError:
            raise Skip("python3-gi is not installed") from None
        self.session = session

    def _call(self, *arguments):
        r = subprocess.run([sys.executable, str(Path(__file__).parent / "interface.py"), *arguments],
                           env=self.session.env, capture_output=True, text=True, timeout=90)
        check(r.returncode == 0, f"{' '.join(arguments)}: {r.stderr.strip()[-600:]}")
        return r.stdout.splitlines()

    def names(self):
        return self._call("list")

    def type(self, name, text, wait=0.5):
        self._call("type", name, text)
        time.sleep(wait)

    def click(self, name, wait=1.0, first=False):
        self._call("click", name, *(["first"] if first else []))
        time.sleep(wait)


@test(gui=True)
def pages(t, name):
    """Every main page opens without errors."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)]}, load="p",
              EffectsPipelines={"enableInputPipeline": True})
        ui = Interface(s)
        for page in ("Output", "Input", "Players", "Recorders"):
            ui.click(page, first=True)
            s.check_log()
            check(("Excluded apps" in ui.names()) == (page in ("Players", "Recorders")), f"the page {page} did not open")
        ui.click("Output", first=True)
        names = ui.names()
        for text in ("Equalizer", "Compressor"):
            check(any(text in n for n in names), f"{text} is not shown in the output page")
        s.stop()


TITLES = {"deepfilternet": "Deep Noise Remover", "reverb": "Reverberation", "rnnoise": "Noise Reduction",
          "speex": "Speech Processor", "midside_equalizer": "Mid-Side Equalizer"}


@test(modes=("single",), gui=True, cases=("1", "2", "3", "4"))
def effect_pages(t, name):
    """The controls of every effect are shown without errors while it is playing."""
    effects = [*EFFECTS, "echo_canceller", "level_meter"][int(name[-1]) - 1::4]
    title = lambda e: TITLES.get(e, e.replace("_", " ").title())
    with t.session() as s:
        begin(s, {e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects})
        ui = Interface(s)
        ui.click("Output", first=True)
        s.play(np.tile(audio.rich(5), (24, 1)))
        for e in effects:
            s.load_preset(e)
            names = wait_for(f"the page of {e}", lambda: [x for x in [ui.names()] if title(e) in x], 8)[0]
            if e not in ("deepfilternet", "harmonizer"):  # they are not installed
                check(len(names) > 25, f"the page of {e} is almost empty: {names}")
            s.check_log()
        s.stop()


@test(gui=True)
def input_switch(t, name):
    """The preference releases the microphone at once, and gets it back."""
    with t.session() as s:
        begin_input(s, True)
        ui = Interface(s)
        with s.record("mic", monitor=False):
            wait_for("processing", lambda: s.graph().sources_of("test_recorder") == [SOURCE])
            ui.click("More Actions")
            ui.click("Preferences", 2.5)
            ui.click("Audio")
            ui.click("Enable input processing")
            wait_for("the recorder to go back to the microphone",
                     lambda: s.graph().sources_of("test_recorder") == ["mic"])
            check(s.graph().targets_of("mic") == ["test_recorder"], "something still reads the microphone")
            ui.click("Enable input processing")
            wait_for("processing again", lambda: s.graph().sources_of("test_recorder") == [SOURCE])
        s.stop()


# The harness itself


@test(modes=("nodes",), cases=("sample", "gap", "crash", "hang", "log"))
def self_check(t, name):
    """The checks can fail. Each defect made on purpose has to be found."""
    from session import Failure

    kind = name.split(".")[1]
    signal = audio.rich(2)
    if kind == "sample":
        wrong = signal.copy()
        wrong[audio.RATE, 0] += 0.01
        d = audio.difference_db(signal, wrong)
        check(audio.difference_db(signal, signal.copy()) == -240 and d > -100, f"one wrong sample gives {d:.0f} dB")
        return
    if kind == "gap":
        tone = audio.stereo(audio.tone(440, 2))
        check(audio.gaps_ms(tone) == [], "a gap was found in a clean tone")
        tone[audio.RATE:audio.RATE + 480] = 0
        check(audio.gaps_ms(tone) == [10.0], f"a gap of 10 ms was measured as {audio.gaps_ms(tone)}")
        return
    with t.session() as s:
        begin(s)
        if kind == "crash":
            s.app.kill()
            s.app.wait()
        elif kind == "hang":
            s.app.send_signal(19)  # SIGSTOP
        elif kind == "log":
            with open(s.artifacts / "easyeffects.log", "a") as f:
                f.write("qrc:/Main.qml:1: TypeError: made on purpose\n")
        try:
            s.stop()
        except (Failure, subprocess.TimeoutExpired):
            return
        finally:
            if s.app.poll() is None:
                s.app.send_signal(18)  # SIGCONT
    check(False, f"the harness did not notice: {kind}")
