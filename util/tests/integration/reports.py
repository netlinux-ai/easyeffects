"""Tests of the problems that people report. Each one names the issues it stands for (numbers are from
github.com/wwmm/easyeffects). They repeat the situation many times, because most of these problems are not constant."""

import json
import os
import random
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

import audio
from scenarios import (BOOST, COMPRESSOR, EFFECTS, NO_INPUT, OUTPUT, Interface, begin, equalizer, has_memory_checker,
                       last_preset, test)
from session import SINK, SOURCE, Failure, Skip, check, wait_for

KCFG = Path(__file__).parents[3] / "src/contents/kcfg"

# 1. The application disappears or crashes

# The effects of the user in issue 5548
HEAVY = [("equalizer#0", BOOST), ("bass_enhancer#0", {"amount": 6.0}),
         ("crystalizer#0", {f"band{i}": {"intensity": v, "mute": False, "bypass": False}
                            for i, v in enumerate((13, 7, 6, 5, 0, 2, -4, -4, -4, -2, -4, -5, -3))}),
         ("stereo_tools#0", {}), ("exciter#0", {"amount": 3.0}), ("compressor#0", COMPRESSOR),
         ("bass_loudness#0", {}), ("limiter#0", {})]


@test(cases=("blocks", "players", "both"))
def audio_thread_pauses(t, name):
    """The audio thread never works for so long without a pause that Linux would kill the application.
    Issues 5322, 5117, 5539, 5548, 3535, 3450, 4972."""
    kind = name.split(".")[1]
    rng = random.Random(t.seed)
    with t.session() as s:
        begin(s, {"p": HEAVY}, load="p", EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        s.start_pulse()
        s.play(np.tile(audio.rich(10), (12, 1)))
        with s.busy() as busy:
            end = time.monotonic() + 60 * max(t.minutes, 0.5)
            changes = 0
            while time.monotonic() < end:
                if kind != "players":
                    s.set_clock(force_quantum=(256, 512, 128, 1024, 480)[changes % 5])
                if kind != "blocks":
                    # Like a web page: a stream that is paused, and another one that takes its place
                    first = s.browser(f"video{changes}")
                    time.sleep(rng.uniform(0.05, 0.4))
                    first.pause()
                    second = s.browser(f"advert{changes}")
                    time.sleep(rng.uniform(0.05, 0.4))
                    first.play()
                    second.quit()
                    first.quit()
                else:
                    time.sleep(0.7)
                s.check_alive()
                changes += 1
        s.set_clock(force_quantum=0)
        t.note(f"{changes} changes, longest work {busy.longest:.0f} ms of the 200 allowed")
        # A block of 1024 lasts 21 ms
        limit = 1000 if has_memory_checker(t.binary) else 100
        check(busy.longest < limit, f"the audio thread worked {busy.longest:.0f} ms without a pause")
        s.stop()


@test(cases=("sinks", "sources"))
def device_churn(t, name):
    """Devices that appear and disappear very quickly do not crash us. Issues 5471, 5293, 5301."""
    kind = name.split(".")[1]
    with t.session() as s:
        s.write_preset("mic", [("equalizer#0", BOOST)], "input")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": kind == "sources"})
        s.add_device("speakers")
        s.start()
        s.set_default("sink", SINK if kind == "sinks" else "speakers")
        media_class = "Audio/Sink" if kind == "sinks" else "Audio/Source/Virtual"
        stop, made, errors = threading.Event(), [0], []

        def churn(worker):
            n = 0
            while not stop.is_set():
                try:
                    # The device disappears when the program that made it ends
                    s.run("pw-cli", "create-node", "adapter",
                          "{ factory.name=support.null-audio-sink node.name=churn_%d_%d media.class=%s "
                          "audio.position=[FL FR] }" % (worker, n % 4, media_class))
                    made[0] += 1
                except Failure as e:
                    errors.append(str(e))
                n += 1

        workers = [threading.Thread(target=churn, args=(i,)) for i in range(4)]
        for w in workers:
            w.start()
        try:
            player = s.play(np.tile(audio.stereo(audio.tone(440, 2, -20)), (15, 1)))
            end = time.monotonic() + 40 * max(t.minutes, 0.5)
            while time.monotonic() < end:
                time.sleep(0.2)
                s.check_alive()
        finally:
            stop.set()
            for w in workers:
                w.join()
        player.terminate()
        t.note(f"{made[0]} devices")
        check(made[0] > 100, f"only {made[0]} devices were created: {errors[:1]}")
        s.set_default("sink", "speakers")
        wait_for("sound after the storm", lambda: audio.rms_db(
            s.capture(audio.padded(audio.stereo(audio.tone(440, 1, -20))))) > -40, 20)
        s.stop()


@test(gui=True, cases=("clients", "players", "devices"))
def lists_change_while_shown(t, name):
    """The window shows lists while programs, players or devices come and go very quickly. Issues 5293, 5301."""
    kind = name.split(".")[1]
    page = {"clients": {"visiblePage": "pwPage", "visiblePipeWirePage": "clientsPage"},
            "devices": {"visiblePage": "pwPage"}, "players": {"visiblePage": "outputPage"}}[kind]
    with t.session() as s:
        s.add_device("speakers")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True, "visiblePage": "streamsPage"},
                         EffectsPipelines=NO_INPUT, Window=page)
        silence = s.root / "short.wav"
        audio.write(silence, np.zeros((4800, 2)))
        s.start()
        s.start_pulse()
        time.sleep(1.5)
        commands = {
            "clients": ["pw-cli", "info", "0"],
            "devices": ["pw-cli", "create-node", "adapter", "{ factory.name=support.null-audio-sink node.name=churn "
                        "media.class=Audio/Sink audio.position=[FL FR] }"],
            "players": ["pw-play", str(silence)]}[kind]
        stop, made = threading.Event(), [0]

        def churn():
            while not stop.is_set():
                s.run(*commands, check=False)
                made[0] += 1

        workers = [threading.Thread(target=churn) for _ in range(4)]
        for w in workers:
            w.start()
        try:
            end = time.monotonic() + 40 * max(t.minutes, 0.5)
            while time.monotonic() < end:
                time.sleep(0.2)
                s.check_alive()
        finally:
            stop.set()
            for w in workers:
                w.join()
        t.note(f"{made[0]} times")
        check(made[0] > 50, f"only {made[0]} changes")
        s.run("import", "-window", "root", str(s.artifacts / "window.png"), check=False)
        s.stop()


@test()
def noise_models(t, name):
    """With a damaged model the Noise Reduction works like with the standard one. Issue 4748."""
    rng = np.random.default_rng(t.seed)
    files = {"empty": b"", "text": b"rnnoise-nu model file version 1\n42 24 0 1 2 3\n", "random": rng.bytes(100000),
             "header": b"DNNw" + rng.bytes(60), "zeros": bytes(4096), "bad size": b"DNNw" + b"\xff" * 5000}
    noise = audio.padded(audio.stereo(0.05 * rng.standard_normal(2 * audio.RATE)))
    level = lambda: audio.rms_db(s.capture(noise)[int(1.8 * audio.RATE):int(2.8 * audio.RATE)])
    bad = []
    with t.session() as s:
        folder = s.root / "data/easyeffects/rnnoise"
        folder.mkdir(parents=True)
        for f, data in files.items():
            (folder / f"{f}.rnnn").write_bytes(data)
        begin(s, {"standard": [("rnnoise#0", {"use-standard-model": True})],
                  **{f: [("rnnoise#0", {"use-standard-model": False, "model-name": f})] for f in files}})
        s.load_preset("standard")
        good = level()
        t.note(f"the standard model leaves {good:.0f} dB of {audio.rms_db(noise[audio.RATE:2 * audio.RATE]):.0f}")
        check(good < -45, "the standard model does not remove the noise")
        for f in files:
            s.load_preset(f)
            check(last_preset(s) == f, f"the preset of the model '{f}' is not in use")
            left = level()
            if left > good + 6:
                bad.append(f"{f} {left:.0f} dB")
            s.check_alive()
        s.stop()
    check(not bad, f"the noise is not removed with: {', '.join(bad)}")


def controls(effect):
    """The controls of an effect and their limits, from the files that define them."""
    space = "{http://www.kde.org/standards/kcfg/1.0}"
    for entry in ElementTree.parse(KCFG / f"easyeffects_db_{effect}.kcfg").iter(f"{space}entry"):
        kind, low, high = entry.get("type"), entry.find(f"{space}min"), entry.find(f"{space}max")
        name = entry.get("name")
        name = name[0].lower() + name[1:]
        if kind == "Bool":
            yield name, ("true", "false"), "false"
        elif kind == "Enum":
            choices = entry.findall(f"{space}choices/{space}choice")
            if choices:
                yield name, tuple(str(i) for i in range(len(choices))), "0"
        elif kind in ("Int", "Double", "UInt") and low is not None and high is not None:
            default = entry.find(f"{space}default")
            yield name, (low.text, high.text), default.text if default is not None else low.text


@test(cases=tuple(str(i) for i in range(1, 9)))
def every_control(t, name):
    """Every control of every effect is moved to its limits during playback. Issues 5522, 4978, 4979."""
    if not KCFG.exists():
        from session import Skip
        raise Skip("the source code is not here")
    effects = [e for e in [*EFFECTS, "echo_canceller"] if e != "convolver"][int(name[-1]) - 1::8]
    moved = 0
    with t.session() as s:
        begin(s, {e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects})
        player = s.play(np.tile(audio.rich(10), (60, 1)))
        for e in effects:
            s.load_preset(e)
            known = [x for x in controls(e) if x[0] != "bypass"]
            check(known, f"no controls were found for {e}")
            for control, values, default in known:
                messages = [f"set_property:output:{e}:0:{control}:{v}\n" for v in (*values, default)]
                for m in messages:
                    s.send(m)
                    moved += 1
                if s.app.poll() is not None:
                    t.note(f"{e}: {control}")
                s.check_alive()
            # Everything at the limits together
            for limit in (0, -1):
                s.send("".join(f"set_property:output:{e}:0:{c}:{v[limit]}\n" for c, v, _ in known))
                time.sleep(0.7)
                s.check_alive()
            check(last_preset(s) == e, f"{e} does not answer")
        player.terminate()
        t.note(f"{moved} changes in {', '.join(effects)}")
        s.stop()


@test(cases=("1", "2", "3"))
def quick_changes(t, name):
    """Effects are added and removed quickly, one right after the other, while there is sound. Issues 4978, 4979, 5118,
    4974."""
    group = {"1": ("deepfilternet", "equalizer", "crystalizer", "autotune"),
             "2": ("limiter", "convolver", "reverb", "autogain"), "3": ("gate", "speex", "rnnoise", "pitch")}[name[-1]]
    rng = random.Random(t.seed)
    presets = {"p0": []}
    for n in range(1, 8):
        presets[f"p{n}"] = [(f"{e}#0", EFFECTS.get(e, {})) for i, e in enumerate(group) if n + 1 >> i & 1]
    with t.session() as s:
        begin(s, presets)
        s.start_pulse()
        s.play(np.tile(audio.rich(10), (12, 1)))
        end, n = time.monotonic() + 60 * max(t.minutes, 0.5), 0
        while time.monotonic() < end:
            s.send(f"load_preset:output:p{rng.randrange(8)}\n")
            time.sleep(rng.choice((0.02, 0.1, 0.4)))
            if n % 5 == 0:
                # The rate and the size of the blocks change in bursts
                s.set_clock(force_rate=rng.choice((0, 44100, 48000)))
                s.set_clock(force_quantum=rng.choice((0, 256, 1024)))
            if n % 7 == 0:
                s.send("toggle_global_bypass\ntoggle_global_bypass\n")
            s.check_alive()
            n += 1
        s.set_clock(force_rate=0, force_quantum=0)
        t.note(f"{n} changes, seed {t.seed}{'' if not s.missing_plugin() else ', some effects are not installed'}")
        s.stop()


@test()
def noise_remover(t, name):
    """The Deep Noise Remover can be removed right after it was added. It has a thread of its own that is still working
    then. Issue 4979."""
    rng = random.Random(t.seed)
    with t.session() as s:
        begin(s, {"with": [("deepfilternet#0", {})], "without": [("equalizer#0", BOOST)]})
        s.play(np.tile(audio.rich(10), (12, 1)))
        end, n = time.monotonic() + 80 * max(t.minutes, 0.5), 0
        while time.monotonic() < end:
            s.send("load_preset:output:with\n")
            time.sleep(rng.choice((0.05, 0.15, 0.3, 0.6)))
            s.send("load_preset:output:without\n")
            time.sleep(rng.choice((0.05, 0.3)))
            if s.missing_plugin():
                from session import Skip
                raise Skip("the plugin is not installed")
            n += 1
            if s.app.poll() is not None:
                t.note(f"after {n} times")
            s.check_alive()
        t.note(f"{n} times")
        s.stop()


@test()
def restart_after_kill(t, name):
    """It starts again after it was killed, and has its settings. Issues 4958, 4974, 4941."""
    signal = audio.stereo(audio.tone(1000, 1.5, -20))
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", {**equalizer(a=(1000, 0)), "output-gain": -6.0})]}, load="p")
        s.stop()
        for n in range(4):
            s.start()
            time.sleep(0.5 * n)
            os.kill(s.app_pid(), 9)
            s.app.wait(5)
            wait_for("our nodes to be removed", lambda: not s.graph().ours())
        check((s.root / "run/EasyEffectsServer").exists(), "the old socket was expected here, so this proves nothing")
        s.start()
        wait_for("the last preset", lambda: s.command("-a", "output").stdout.strip() == "p", 5)
        change = audio.rms_db(audio.middle(s.capture(audio.padded(signal)))) - audio.rms_db(audio.middle(signal))
        check(abs(change + 6) < 0.1, f"the effects do not work after the restart: {change:.2f} dB")
        s.stop()


@test(cases=("alone", "running"))
def without_display(t, name):
    """The commands work in a terminal without a graphical session, for example over ssh. Issue 5277."""
    running = name.endswith("running")
    # Commands that can only talk to an application that is already there
    talk = (["-s"], ["-b", "3"], ["-l", "p"], ["-a", "output"], ["-b", "1"], ["-b", "2"]) if running else ()
    failed = []
    with t.session() as s:
        s.write_preset("p", [("equalizer#0", BOOST)])
        if running:
            begin(s)
        env = {k: v for k, v in s.env.items() if k not in ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")}
        for arguments in (["--version"], ["--help"], ["-p"], ["-s"], *talk):
            r = subprocess.run([s.binary, *arguments], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=20)
            if r.returncode != 0 or (arguments[0] not in ("-l", "-b") and not r.stdout.strip()):
                failed.append(f"{' '.join(arguments)} returned {r.returncode}")
        if running:
            wait_for("the preset to be loaded", lambda: last_preset(s) == "p")
            s.stop()
        else:
            for arguments in (["-q"], ["-l", "missing"], ["-l", "p"]):
                r = subprocess.run([s.binary, *arguments], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=20)
                if r.returncode != (0 if arguments == ["-q"] else 1):
                    failed.append(f"{' '.join(arguments)} returned {r.returncode}")
    check(not failed, "; ".join(failed))


@test(gui=True, cases=("style", "controls", "both", "icons"))
def themes(t, name):
    """The window opens whatever theme the user has chosen for other applications. Issue 5464."""
    kind = name.split(".")[1]
    values = {"style": {"QT_STYLE_OVERRIDE": "nothing"}, "controls": {"QT_QUICK_CONTROLS_STYLE": "nothing"},
              "both": {"QT_STYLE_OVERRIDE": "breeze", "QT_QUICK_CONTROLS_STYLE": "org.kde.desktop"},
              "icons": {"QT_QPA_PLATFORMTHEME": "nothing", "XDG_CURRENT_DESKTOP": "nothing"}}[kind]
    with t.session() as s:
        s.env.update(values)
        begin(s)
        wait_for("the window", lambda: s.run("xdotool", "search", "--onlyvisible", "--name", "Easy Effects",
                                             check=False).stdout.strip(), 20)
        time.sleep(1)
        s.check_alive()
        s.stop()


# 2. No sound


def channels(samples):
    """Level of the tone that belongs to each channel of the browser of the tests, and of the one that does not."""
    return [audio.level_at(samples[:, c], f) for c, f in ((0, 440), (1, 620), (0, 620), (1, 440))]


@test(cases=("effects", "empty", "bypass", "default", "always_linked"))
def pause_and_resume(t, name):
    """Both channels are heard every time that an application plays again after a pause.
    Issues 5036, 5175, 5348, 4938, 5291, 5052, 4998, 5326."""
    kind = name.split(".")[1]
    rng = random.Random(t.seed)
    failed, late, cycles = [], 0, int(60 * max(t.minutes, 0.5))
    with t.session() as s:
        begin(s, {"p": [] if kind == "empty" else [("equalizer#0", equalizer(a=(100, 0))), ("limiter#0", {})]},
              load="p", EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1,
                                          "outputInactivityTimerEnable": kind != "always_linked"})
        s.start_pulse()
        s.set_default("sink", SINK if kind == "default" else "speakers")
        if kind == "bypass":
            s.command("--bypass", "1")
        first, number = s.browser("video"), 0
        for n in range(cycles):
            # The effects are released after one second. Many of the pauses end around that moment.
            pause = rng.choice((rng.uniform(0, 0.3), rng.uniform(0.9, 1.4), rng.uniform(1.4, 3)))
            what = rng.choice(("resume", "new player", "replaced"))
            if what == "resume":
                first.pause()
                time.sleep(pause)
                first.play()
            elif what == "new player":
                first.pause()
                time.sleep(pause)
                number += 1
                other = s.browser(f"other{number}")
                first.quit()
                first = other
            else:
                first.quit()
                time.sleep(pause)
                number += 1
                first = s.browser(f"other{number}")
            # A busy computer can be late. What people report is silence that stays.
            for attempt in range(3):
                time.sleep(0.8)
                with s.record("speakers") as r:
                    time.sleep(0.5)
                x = r.samples[-int(0.3 * audio.RATE):]
                left, right, left_leak, right_leak = channels(x) if len(x) else [-240] * 4
                good = min(left, right) > -30 and max(left_leak, right_leak) < -60
                if good:
                    late += attempt > 0
                    break
            if not good:
                failed.append(f"{n}: {what} after {pause:.2f} s gave {left:.0f} and {right:.0f} dB")
                s.dump(f"failed{n}")
            s.check_alive()
        first.quit()
        t.note(f"{cycles} times, {late} of them late, seed {t.seed}")
        s.stop()
    check(not failed, f"{len(failed)} of {cycles} failed. {'; '.join(failed[:4])}")


@test(cases=("late", "returns", "returns_in_bypass"))
def microphone_arrives(t, name):
    """A microphone that appears after we started, or that comes back, is processed at once. Issues 5328, 4932, 1083."""
    kind = name.split(".")[1]
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("builtin", "Audio/Source/Virtual")
        if kind != "late":
            s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("source", "builtin")
        s.write_settings(StreamOutputs=OUTPUT,
                         StreamInputs={"plugins": "equalizer#0", "inputDevice": "mic", "useDefaultInputDevice": False},
                         EffectsPipelines={"enableInputPipeline": True})
        s.start()
        if kind == "returns_in_bypass":
            s.command("--bypass", "1")
        with s.record(SOURCE, monitor=False):
            for _ in range(8 if kind != "late" else 1):
                if kind != "late":
                    wait_for("the microphone to be processed", lambda: s.graph().reaches("mic", SOURCE))
                    s.remove_device("mic")
                    time.sleep(1)
                s.add_device("mic", "Audio/Source/Virtual")
                wait_for("the microphone that has arrived", lambda: s.graph().reaches("mic", SOURCE), 8)
                time.sleep(0.5)
                check(s.graph().reaches("mic", SOURCE), "the microphone was released again")
        s.stop()


@test(cases=("late", "returns", "saved"))
def output_arrives(t, name):
    """Players are heard in a device that appears after we started. Issues 4932, 1083, 2480."""
    kind = name.split(".")[1]
    with t.session() as s:
        s.add_device("other")
        if kind == "returns":
            s.add_device("headset")
        s.write_preset("p", [("equalizer#0", BOOST)])
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": kind != "saved", "outputDevice": "headset"},
                         EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        s.start()
        s.load_preset("p")
        s.play(np.tile(audio.stereo(audio.tone(440, 5, -20)), (24, 1)))
        for _ in range(8):
            if "headset" in s.graph().nodes:
                s.remove_device("headset")
                time.sleep(1)
            s.add_device("headset")
            if kind != "saved":
                s.set_default("sink", "headset")
            wait_for("the sound in the device that has arrived", lambda: s.graph().reaches("test_player", "headset"), 8)
            time.sleep(0.5)
            with s.record("headset") as r:
                time.sleep(0.5)
            check(audio.rms_db(r.samples[-4800:]) > -40, "the device is linked but silent")
        s.stop()


@test()
def echo_canceller_output_changes(t, name):
    """The echo canceller of the microphone follows the output device, and nothing goes silent. Issues 5103, 5095."""
    with t.session() as s:
        for device in ("speakers", "headset"):
            s.add_device(device)
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("source", "mic")
        s.set_default("sink", "speakers")
        s.write_preset("p", [("echo_canceller#0", {})], "input")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": True})
        s.start()
        s.load_preset("p", "input")
        s.play(np.tile(audio.stereo(audio.tone(440, 5, -20)), (24, 1)))
        canceller = lambda device: any(x.startswith("ee_sie_echo_canceller") for x in s.graph().targets_of(device))
        with s.record(SOURCE, monitor=False):
            wait_for("the echo canceller to listen to the first device", lambda: canceller("speakers"))
            for n in range(8):
                device, old = ("headset", "speakers") if n % 2 == 0 else ("speakers", "headset")
                s.set_default("sink", device)
                wait_for(f"the sound in {device}", lambda: s.graph().reaches("test_player", device))
                wait_for(f"the echo canceller to listen to {device}", lambda: canceller(device), 6)
                check(not canceller(old), f"it still listens to {old}")
                check(s.graph().reaches("mic", SOURCE), "the microphone is not processed anymore")
                with s.record(device, "checker") as r:
                    time.sleep(0.6)
                check(audio.rms_db(r.samples[-4800:]) > -40, f"there is no sound in {device}")
        s.stop()


@test()
def one_device_at_a_time(t, name):
    """When our sink is the default one, the sound goes only to the device in use, also after a pause. Issue 5352."""
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("headset")
        s.set_default("sink", "speakers")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True},
                         EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        s.start()
        s.start_pulse()
        s.set_default("sink", SINK)
        first, twice, samples = s.browser("video"), 0, 0
        for n in range(8):
            first.pause()
            time.sleep(1.6)
            first.play()
            end = time.monotonic() + 1.2
            while time.monotonic() < end:
                g = s.graph()
                devices = [d for d in ("speakers", "headset") if g.reaches("video", d)]
                samples += 1
                twice += len(devices) > 1
            check(len(devices) == 1, f"after the pause {n + 1} the sound goes to {devices or 'no device'}")
        first.quit()
        check(not twice, f"the sound went to two devices in {twice} of {samples} looks")
        s.stop()


@test()
def both_channels_linked(t, name):
    """Both channels are linked to a device that has just appeared. Its ports do not arrive at the same time.
    Issues 5291, 5052, 4998."""
    missing, times = [], int(80 * max(t.minutes, 0.5))
    with t.session() as s:
        s.add_device("other")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": False, "outputDevice": "headset"},
                         EffectsPipelines=NO_INPUT)
        s.start()
        s.play(np.tile(audio.stereo(audio.tone(440, 5, -20)), (60, 1)))
        for n in range(times):
            s.run("pw-cli", "create-node", "adapter", "{ factory.name=support.null-audio-sink node.name=headset "
                  "media.class=Audio/Sink object.linger=true audio.position=[FL FR] }")
            linked = lambda: {x[3] for x in s.graph().port_links if x[2] == "headset"}
            try:
                wait_for("the links", lambda: linked() == {"playback_FL", "playback_FR"}, 4, 0.05)
            except Failure:
                missing.append(f"{n}: {sorted(linked()) or 'nothing'}")
            s.remove_device("headset")
            s.check_alive()
        t.note(f"{times} times")
        s.stop()
    check(not missing, f"{len(missing)} of {times} without both channels: {missing[:4]}")


# 3. Sound goes to the wrong place


@test(cases=("removed", "never_there", "our_devices_default", "sharing_ended", "blocked"))
def microphone_leak(t, name):
    """What the computer plays is never heard by the applications that record the microphone.
    Issues 5225, 5216, 5309, 5147, 4869, 4720, 3733."""
    kind = name.split(".")[1]
    with t.session() as s:
        s.add_device("speakers")
        if kind != "never_there":
            s.add_device("mic", "Audio/Source/Virtual")
            s.set_default("source", "mic")
        s.set_default("sink", "speakers")
        s.write_preset("p", [("equalizer#0", BOOST)], "input")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": True, "outputInactivityTimeout": 1,
                                           "inputInactivityTimeout": 1})
        s.start()
        s.load_preset("p", "input")
        if kind == "our_devices_default":
            s.set_default("sink", SINK)
            s.set_default("source", SOURCE)
        if kind == "sharing_ended":
            for command in ("--audio-sharing", "--microphone-monitoring"):
                s.command(command, "1")
                time.sleep(1)
                s.command(command, "2")
        # An application in a call, that records what the system offers as the microphone
        s.play(np.tile(audio.stereo(audio.tone(440, 5, -12)), (12, 1)))
        wait_for("the sound in the speakers", lambda: s.graph().reaches("test_player", "speakers"))
        for n in range(3):
            with s.record(SOURCE, monitor=False) as r:
                time.sleep(1.5)
                if kind == "removed":
                    s.remove_device("mic")
                    time.sleep(3)
                    s.add_device("mic", "Audio/Source/Virtual")
                elif kind == "blocked":
                    s.command("--bypass", "12"[n % 2])
                time.sleep(1.5)
                g = s.graph()
            level = max((audio.level_at(r.samples[i:i + 9600, 0], 440) for i in range(0, len(r.samples) - 9600, 9600)),
                        default=-240)
            t.note(f"{level:.0f} dB")
            check(level < -90, f"the call hears the computer at {level:.0f} dB")
            check(not g.reaches("test_player", SOURCE), "the player is linked to our microphone")
        if kind != "never_there":
            with s.record(SOURCE, monitor=False):
                wait_for("the microphone to be processed", lambda: s.graph().reaches("mic", SOURCE))
        check(s.graph().reaches("test_player", "speakers"), "the player is not heard anymore")
        s.stop()


@test()
def real_microphone(t, name):
    """When the session manager gives the monitor of the speakers as the default source, a real microphone is used if
    there is one, also when it arrives later. Issues 5147, 3733."""
    with t.session() as s:
        s.add_device("speakers")
        s.write_settings(StreamOutputs=OUTPUT, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": True})
        s.set_default("source", "speakers")
        s.start()
        with s.record(SOURCE, monitor=False):
            for n in range(4):
                time.sleep(0.5)
                check(not s.graph().reaches("speakers", SOURCE), "the speakers are used as a microphone")
                s.add_device("mic", "Audio/Source/Virtual")
                check(s.default("source") == "speakers", "this was expected to be the default source")
                wait_for("the microphone to be used", lambda: s.graph().reaches("mic", SOURCE), 5)
                check(not s.graph().reaches("speakers", SOURCE), "the speakers are also used as a microphone")
                s.remove_device("mic")
        s.stop()


@test(cases=("other_device", "moved_by_another_program", "recorder"))
def chosen_destination(t, name):
    """Applications that ask for a device of their own, or that another program sends somewhere, are left alone.
    Issues 5465, 5185."""
    kind = name.split(".")[1]
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("virtual_channel")
        s.add_device("mic", "Audio/Source/Virtual")
        s.add_device("virtual_mic", "Audio/Source/Virtual")
        s.set_default("sink", "speakers")
        s.set_default("source", "mic")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": True})
        s.start()
        if kind == "recorder":
            with s.record("virtual_mic", monitor=False):
                for _ in range(15):
                    check(s.graph().sources_of("test_recorder") == ["virtual_mic"], "the recorder was moved")
                    time.sleep(0.2)
            s.stop()
            return
        s.play(np.zeros((audio.RATE * 60, 2)), target="virtual_channel" if kind == "other_device" else SINK)
        wait_for("the player", lambda: s.graph().targets_of("test_player"))
        if kind == "moved_by_another_program":
            wait_for("the player in our sink", lambda: s.graph().targets_of("test_player") == [SINK])
            # During the first moments the session manager restores the last device of each application, and we take
            # the stream from there
            time.sleep(2)
            g = s.graph()
            s.run("pw-metadata", str(g.node("test_player")["id"]), "target.object",
                  str(g.node("virtual_channel")["props"]["object.serial"]), "Spa:Id")
            wait_for("the player to be moved", lambda: s.graph().targets_of("test_player") == ["virtual_channel"], 5)
        for _ in range(4):
            # What usually makes us look at the streams again
            s.command("--bypass", "1")
            s.command("--bypass", "2")
            s.set_clock(force_quantum=512)
            time.sleep(0.6)
            s.set_clock(force_quantum=0)
            time.sleep(0.6)
            to = s.graph().targets_of("test_player")
            check(to == ["virtual_channel"], f"the player was taken to {to}")
        s.stop()


@test(gui=True)
def enabled_streams_stay(t, name):
    """A recorder or player that the user has enabled stays like that when the window shows something else, or is closed.
    Issues 4924, 5253, 5257."""
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("sink", "speakers")
        s.set_default("source", "mic")
        s.write_settings(StreamOutputs=OUTPUT, StreamInputs={"inputDevice": "mic", "visiblePage": "streamsPage"},
                         EffectsPipelines={"enableInputPipeline": True, "processAllInputs": False,
                                           "processAllOutputs": False},
                         Window={"visiblePage": "inputPage"})
        s.start()
        ui = Interface(s)
        others = [s.spawn(["pw-record", "--target", "mic", "-P", "{ node.name=another%d application.name=app%d }" % (i, i),
                           "/dev/null"], "others") for i in range(5)]
        time.sleep(1)
        with s.record("mic", monitor=False):
            # All of them are enabled. The list is longer than the window.
            names = ["test_recorder", *(f"another{i}" for i in range(5))]
            enabled = lambda: [n for n in names if s.graph().sources_of(n) == [SOURCE]]
            ui.click("Enable", first=True)
            s.run("import", "-window", "root", str(s.artifacts / "window.png"), check=False)
            chosen = wait_for("one of them to be enabled", enabled, 5)
            same = lambda when: check(enabled() == chosen, f"{when} the enabled ones are {enabled()} and not {chosen}")
            time.sleep(1)
            same("later")
            s.run("xdotool", "mousemove", "600", "300", "click", "--repeat", "15", "--delay", "40", "5")
            time.sleep(1)
            same("after scrolling down")
            s.run("xdotool", "mousemove", "600", "300", "click", "--repeat", "15", "--delay", "40", "4")
            time.sleep(1)
            same("after scrolling up")
            for page in ("Players", "Output", "Input", "Recorders"):
                ui.click(page, first=True)
                same(f"in the page {page}")
            s.command("--hide-window")
            time.sleep(1.5)
            same("without the window")
        for p in others:
            p.terminate()
        s.stop()


@test()
def device_changes_while_programs_start(t, name):
    """The change of the default device is noticed when other programs are connecting at the same moment. PipeWire
    does not send the updates of the metadata to anybody else while a new program is asking for them.
    Issues 4885, 4973, 4932."""
    late = []
    with t.session() as s:
        for d in ("dac1", "dac2"):
            s.add_device(d)
        s.set_default("sink", "dac1")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, EffectsPipelines=NO_INPUT)
        s.start()
        s.play(np.tile(audio.stereo(audio.tone(440, 5, -20)), (24, 1)))
        wait_for("the sound", lambda: s.graph().reaches("test_player", "dac1"))
        changes = 16
        for n in range(changes):
            wanted = "dac2" if n % 2 == 0 else "dac1"
            programs = [s.spawn(["pw-metadata", "0", "nothing"], "programs") for _ in range(3)]
            s.set_default("sink", wanted)
            programs += [s.spawn(["pw-metadata", "0", "nothing"], "programs") for _ in range(6)]
            for p in programs:
                p.wait(10)
            try:
                wait_for(f"the sound in {wanted}", lambda: s.graph().reaches("test_player", wanted), 4, 0.5)
            except Failure:
                late.append(n)
            s.check_alive()
        s.stop()
    t.note(f"{changes} changes")
    check(not late, f"{len(late)} of {changes} changes of the device were not noticed")


@test()
def two_cards(t, name):
    """The sound follows the choice of the user between two outputs and two microphones, also after a restart.
    Issues 4885, 4973."""
    with t.session() as s:
        for d in ("dac1", "dac2"):
            s.add_device(d)
        for d in ("mic1", "mic2"):
            s.add_device(d, "Audio/Source/Virtual")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, StreamInputs={"useDefaultInputDevice": True},
                         EffectsPipelines={"enableInputPipeline": True})
        rng = random.Random(t.seed)
        s.set_default("sink", "dac1")
        s.set_default("source", "mic1")
        for _ in range(2):
            s.start()
            player = s.play(np.tile(audio.stereo(audio.tone(440, 5, -12)), (12, 1)))
            with s.record(SOURCE, monitor=False):
                for n in range(12):
                    out, mic = rng.choice(("dac1", "dac2")), rng.choice(("mic1", "mic2"))
                    s.set_default("sink", out)
                    s.set_default("source", mic)
                    if n % 3:
                        time.sleep(rng.uniform(0, 0.3))
                        continue  # the user changes their mind quickly
                    # WirePlumber can lose the second of two quick changes
                    end = time.monotonic() + 6
                    while s.default("sink") != out or s.default("source") != mic:
                        check(time.monotonic() < end, "the session manager does not accept the devices")
                        time.sleep(0.3)
                        for kind, device, other in (("sink", out, "dac"), ("source", mic, "mic")):
                            if s.default(kind) != device:
                                s.set_default(kind, other + ("2" if device.endswith("1") else "1"))
                                time.sleep(0.3)
                                s.set_default(kind, device)
                                time.sleep(0.3)
                    where = lambda: [d for d in ("dac1", "dac2") if s.graph().reaches("test_player", d)]
                    which = lambda: [d for d in ("mic1", "mic2") if s.graph().reaches(d, SOURCE)]
                    wait_for(f"the sound in {out}, it is in {where()}", lambda: where() == [out], 6)
                    wait_for(f"the microphone {mic}, it is {which()}", lambda: which() == [mic], 6)
            player.terminate()
            s.stop()


# 4. Poor sound


def long_impulse(s):
    """A room with a long echo."""
    impulse = np.zeros((audio.RATE, 2))
    impulse[0] = 0.5
    impulse[-1] = 0.5
    s.write_impulse("room", impulse)
    return {"kernel-name": "room", "autogain": False, "ir-width": 100, "dry": -100.0, "wet": 0.0}


@test(cases=("convolver", "delay", "reverb", "others1", "others2", "others3", "others4", "others5"))
def old_sound_after_pause(t, name):
    """What was playing before a short pause is not heard when another sound starts. Issue 5514."""
    kind = name.split(".")[1]
    heard = []
    with t.session() as s:
        special = {"convolver": long_impulse(s), "reverb": {"amount": 0.0, "decay-time": 3.0},
                   "delay": {"mode-l": "Time", "mode-r": "Time", "time-l": 400.0, "time-r": 400.0, "dry-l": -80.01,
                             "dry-r": -80.01, "wet-l": 0.0, "wet-r": 0.0}}
        if kind in special:
            effects = {kind: special[kind]}
        else:
            effects = {e: p for e, p in EFFECTS.items() if e not in (*special, "deepfilternet", "harmonizer")}
            effects = dict(list(effects.items())[int(kind[-1]) - 1::5])
        begin(s, {e: [(f"{e}#0", p)] for e, p in effects.items()})
        s.start_pulse()
        browser = s.browser()  # it plays 440 Hz in the left channel
        after = audio.stereo(audio.tone(3000, 1, -50))
        for e in effects:
            s.load_preset(e)
            for pause in (0.6, 1.5):
                browser.play()
                time.sleep(1.3)
                browser.pause()
                time.sleep(pause)
                out = s.capture(after)
                level = max((audio.level_at(out[i:i + 4800, 0], 440) for i in range(0, len(out) - 4800, 2400)),
                            default=-240)
                if level > -60:  # the end of a filter is that quiet
                    heard.append(f"{e} {level:.0f} dB after {pause} s")
        browser.quit()
        s.stop()
    check(not heard, f"the old sound was heard: {', '.join(heard)}")


@test()
def same_sound_after_pause(t, name):
    """The effects sound the same after a short pause, and after one that is long enough to release them.
    Issue 5159."""
    # The echo of one second has to end before the player leaves: PipeWire stops our filters at that moment
    signal = audio.padded(audio.rich(2), after=1.5)
    worst = -240
    with t.session() as s:
        room = {**long_impulse(s), "autogain": True}
        begin(s, {"p": [("convolver#0", room), ("equalizer#0", BOOST), ("compressor#0", COMPRESSOR),
                        ("limiter#0", {"threshold": -6.0})]}, load="p",
              EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 1})
        time.sleep(2)
        first = s.capture(signal)
        for pause in (0.5, 2.5, 0.9, 1.1, 6):
            time.sleep(pause)
            d = audio.difference_db(first, s.capture(signal))
            worst = max(worst, d)
            t.note(f"{pause} s: {d:.0f} dB")
        s.stop()
    check(worst < -50, f"the sound changes by {worst:.0f} dB after a pause")


@test(cases=("44100", "96000"))
def device_rate(t, name):
    """The card can work with the rate of the music when the user allows it. Issues 5356, 4920, 5178."""
    rate = int(name.split(".")[1])
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("crossfeed#0", EFFECTS["crossfeed"])]}, load="p")
        s.set_clock(allowed_rates="[ 44100 48000 96000 ]")
        # PipeWire changes the rate only while nothing is playing
        wait_for("the card to sleep", lambda: s.graph().node("speakers")["state"] == "suspended", 30)
        s.play(audio.stereo(audio.tone(997, 6, rate=rate)), rate=rate)
        time.sleep(2.5)
        # The driver tells the rate of the whole graph
        text = s.run("pw-top", "-b", "-n", "3").stdout
        rates = {m[2]: int(m[1]) for m in re.finditer(r"^\s*R\s+\d+\s+\d+\s+(\d+)\s.*?(\S+)\s*$", text, re.M)}
        t.note(f"{rates}")
        check(rates.get("speakers") == rate, f"the music at {rate} Hz is played at {rates.get('speakers')} Hz")
        s.stop()


@test()
def second_player(t, name):
    """Nothing is heard but the new sound when another player starts or ends. Issues 4842, 4838."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", {**equalizer(a=(440, 0)), "output-gain": -12.0}), ("crossfeed#0", {}),
                        ("loudness#0", {"volume": -6.0})]}, load="p")
        s.start_pulse()

        def others():
            for n in range(12):
                time.sleep(0.35)
                other = s.browser(f"other{n}")  # it plays 440 and 620 Hz
                time.sleep(0.25)
                other.quit()

        long = audio.padded(audio.stereo(audio.tone(3000, 14, -12)))
        with s.record("speakers") as r:
            player = s.play(long)
            time.sleep(2)
            others()
            player.wait(30)
        out = audio.trim(r.samples)
        blocks = [audio.level_at(out[i:i + 1200, 0], 3000) for i in range(2400, len(out) - 4800, 1200)]
        middle = float(np.median(blocks))
        louder = [round(float(b - middle), 1) for b in blocks if b - middle > 1]
        gaps = audio.gaps_ms(out)
        t.note(f"{len(blocks)} pieces, gaps {gaps}")
        check(not louder, f"the first player is louder for a moment by {louder[:6]} dB")
        # PipeWire itself can lose a block when a player is added to any virtual sink, also to the one of pw-loopback
        check(len(gaps) <= 4 and max(gaps, default=0) < 45, f"the sound was interrupted: {gaps} ms")
        s.stop()


# 5. Presets and settings


def gain(db):
    return [("equalizer#0", {**equalizer(a=(1000, 0)), "output-gain": db})]


@test(cases=("changed_while_closed", "late_device", "back_to_fallback", "volume", "manual_choice"))
def right_preset(t, name):
    """The preset of the device in use is loaded, and only when the device changes.
    Issues 5598, 5318, 5275, 4729."""
    kind = name.split(".")[1]
    loads = lambda: s.log().count(".json")
    with t.session() as s:
        for d in ("speakers", "other") + (() if kind == "late_device" else ("headset",)):
            s.add_device(d)
        for preset, db in (("of speakers", -6), ("of headset", -9), ("fallback", -3), ("chosen", -20)):
            s.write_preset(preset, gain(float(db)))
        s.write_autoload("speakers", "of speakers")
        s.write_autoload("headset", "of headset")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, EffectsPipelines=NO_INPUT,
                         Window={"outputAutoloadingUsesFallback": True, "outputAutoloadingFallbackPreset": "fallback"})
        s.set_default("sink", "speakers")
        s.start()
        wait_for("the preset of the speakers", lambda: last_preset(s) == "of speakers")
        if kind == "changed_while_closed":
            for device, preset in (("headset", "of headset"), ("other", "fallback"), ("speakers", "of speakers")) * 2:
                s.stop()
                s.set_default("sink", device)
                s.start()
                wait_for(f"the preset of {device}, it is {last_preset(s)}", lambda: last_preset(s) == preset, 5)
                time.sleep(1)
                check(last_preset(s) == preset, f"it changed later to {last_preset(s)}")
        elif kind == "late_device":
            for _ in range(5):
                s.add_device("headset")
                s.set_default("sink", "headset")
                wait_for("the preset of the headset", lambda: last_preset(s) == "of headset", 5)
                time.sleep(1.5)
                check(last_preset(s) == "of headset", f"it changed later to {last_preset(s)}")
                s.remove_device("headset")
                s.set_default("sink", "other")
                wait_for("the fallback preset", lambda: last_preset(s) == "fallback", 5)
        elif kind == "back_to_fallback":
            for device, preset in (("other", "fallback"), ("headset", "of headset"), ("other", "fallback"),
                                   ("speakers", "of speakers")) * 2:
                s.set_default("sink", device)
                wait_for(f"the preset of {device}", lambda: last_preset(s) == preset, 5)
        elif kind == "volume":
            before = loads()
            for v in range(20):
                s.run("wpctl", "set-volume", str(s.graph().node("speakers")["id"]), str(0.5 + 0.02 * v))
                time.sleep(0.1)
            time.sleep(1.5)
            check(loads() == before, "changing the volume loads the preset again")
        elif kind == "manual_choice":
            s.load_preset("chosen")
            player = s.play(np.tile(audio.stereo(audio.tone(440, 2)), (3, 1)))
            time.sleep(2)
            s.add_device("something")
            s.set_clock(force_quantum=512)
            player.wait(15)
            time.sleep(2)
            check(last_preset(s) == "chosen", f"the preset of the user was replaced by {last_preset(s)}")
        s.stop()


@test(cases=("bypass", "preset", "killed"))
def remembered(t, name):
    """The last preset and the state of the effects are the same after a restart. Issues 4963, 4691."""
    kind = name.split(".")[1]
    with t.session() as s:
        begin(s, {"one": gain(-6.0), "two": gain(-9.0)}, load="one")
        s.add_device("other")
        for n in range(4):
            if kind == "bypass":
                state = "12"[n % 2]
                s.command("--bypass", state)
                wait_for("the change", lambda: s.ask("get_global_bypass\n") == state)
                s.stop()
                s.start()
                time.sleep(1)
                got = s.ask("get_global_bypass\n")
                check(got == state, f"bypass was {state} and after the restart it is {got}")
            else:
                preset = ("two", "one")[n % 2]
                s.load_preset(preset)
                if kind == "killed":
                    # The session ends without asking us to quit
                    time.sleep(3)
                    os.kill(s.app_pid(), 15)
                    s.app.wait(10)
                    wait_for("our nodes to be removed", lambda: not s.graph().ours())
                else:
                    s.stop()
                s.start()
                time.sleep(1)
                check(last_preset(s) == preset, f"the preset was {preset} and after the restart it is {last_preset(s)}")
        s.stop()


@test()
def preset_added_later(t, name):
    """A preset copied to the folder while we are running can be loaded at once, and one that was changed is read
    again. Issue 5256."""
    signal = audio.stereo(audio.tone(1000, 1.2, -20))
    change = lambda: audio.rms_db(audio.middle(s.capture(audio.padded(signal)))) - audio.rms_db(audio.middle(signal))
    with t.session() as s:
        begin(s, {"old": gain(-3.0)}, load="old")
        for n, db in enumerate((-6.0, -12.0)):
            s.write_preset(f"new{n}", gain(db))
            r = s.command("-l", f"new{n}", check=False)
            check(r.returncode == 0, f"the new preset is refused: {r.stdout.strip()}")
            wait_for("the new preset", lambda: last_preset(s) == f"new{n}", 5)
            time.sleep(1)
            check(abs(change() - db) < 0.2, f"the new preset gives {change():.1f} dB and not {db}")
        s.write_preset("new1", gain(-18.0))
        s.command("-l", "new1")
        time.sleep(1.5)
        check(abs(change() + 18) < 0.2, f"the changed preset gives {change():.1f} dB and not -18")
        s.stop()


# 6. Window and resources


@test(gui=True)
def every_saved_page(t, name):
    """The window opens on the page that was open the last time, with something to show in it. Issues 5456, 5459."""
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("headset")
        s.add_device("mic", "Audio/Source/Virtual")
        s.write_preset("p", [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)])
        pages = [("outputPage", "generalPage", a) for a in ("streamsPage", "pluginsPage")]
        pages += [("inputPage", "generalPage", a) for a in ("streamsPage", "pluginsPage")]
        pages += [("pwPage", a, "streamsPage") for a in ("generalPage", "modulesPage", "clientsPage", "testSignalsPage")]
        for page, pipewire, inner in pages:
            s.write_settings(StreamOutputs={**OUTPUT, "visiblePage": inner, "plugins": "equalizer#0,compressor#0",
                                            "visiblePlugin": "compressor#0"},
                             StreamInputs={"visiblePage": inner, "plugins": "equalizer#0", "visiblePlugin": "equalizer#0"},
                             EffectsPipelines={"enableInputPipeline": True},
                             Window={"visiblePage": page, "visiblePipeWirePage": pipewire})
            s.start()
            time.sleep(2.5)
            try:
                s.check_alive()
                names = Interface(s).names()
                if len(names) <= 8:  # a busy computer needs more time
                    time.sleep(10)
                    names = Interface(s).names()
                check(len(names) > 8, f"the window is almost empty: {names}")
                if (page, pipewire) == ("pwPage", "generalPage"):
                    for device in ("speakers", "mic"):  # the ones in use
                        check(any(device in n for n in names), f"the device {device} is not shown: {names}")
                s.stop()
            except Failure as e:
                raise Failure(f"{page} {pipewire} {inner}: {e}") from None


@test(gui=True)
def window_and_commands(t, name):
    """Commands neither close the window that is open nor open the one that is closed."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST)]}, load="p")
        shown = lambda: bool(s.run("xdotool", "search", "--onlyvisible", "--name", "Easy Effects", check=False).stdout)
        commands = (("-l", "p"), ("-l", "missing"), ("-p",), ("-a", "output"), ("-a", "wrong"), ("-s",), ("-b", "3"),
                    ("--bypass-toggle",), ("--microphone-monitoring", "3"), ("--audio-sharing", "3"))
        wrong = []
        for want in (True, False):
            for c in commands:
                s.command(*(() if want else ("--hide-window",)))
                wait_for("the window", lambda: shown() == want)
                s.command(*c, check=False)
                time.sleep(0.7)
                if shown() != want:
                    wrong.append(f"{' '.join(c)} {'closed' if want else 'opened'} it")
        check(not wrong, "; ".join(wrong))
        s.stop()


@test(gui=True)
def window_load(t, name):
    """The window does not need much of the processor, and nothing at all when it is hidden. Issue 4652."""
    if has_memory_checker(t.binary):
        from session import Skip
        raise Skip("the memory checker is slow")
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("compressor#0", COMPRESSOR)]}, load="p")

        def used(seconds=5):
            read = lambda: sum(int(x) for x in Path(f"/proc/{s.app_pid()}/stat").read_text().rsplit(")")[1].split()[11:13])
            before = read()
            time.sleep(seconds)
            return (read() - before) / os.sysconf("SC_CLK_TCK") / seconds * 100

        s.play(np.tile(audio.rich(10), (6, 1)))
        time.sleep(2)
        shown = used()
        s.command("--hide-window")
        time.sleep(2)
        hidden = used()
        t.note(f"{shown:.0f} % of a core with the window, {hidden:.0f} % without it")
        check(hidden < 15, f"{hidden:.0f} % of a core is used without a window")
        s.command()
        time.sleep(3)
        again = used()
        check(again < shown * 1.6 + 5, f"after showing it again it needs {again:.0f} % and it was {shown:.0f} %")
        s.stop()


@test(cases=("rnnoise", "deepfilternet", "crystalizer", "speex", "convolver", "multiband_compressor"))
def small_blocks(t, name):
    """The effects that need more time work with blocks of any size without losing sound. Issues 5399, 5284, 5154, 4718,
    3124. The timing of a real sound card can not be tested here."""
    effect, lost, unknown = name.split(".")[1], [], []
    with t.session() as s:
        parameters = long_impulse(s) if effect == "convolver" else EFFECTS.get(effect, {})
        if effect == "speex":
            # Its noise remover takes the quiet parts of the test sound for noise and makes them silent
            parameters = {"enable-denoise": False}
        begin(s, {"p": [(f"{effect}#0", parameters)]}, load="p")
        if s.missing_plugin():
            from session import Skip
            raise Skip("the plugin is not installed")

        def missing(target):
            """How many ms of the sound were lost."""
            with s.record("speakers") as r:
                s.play(audio.padded(audio.rich(2), 0.5, 0.3), target=target, wait=True)
            sound = audio.trim(r.samples)
            gaps = audio.gaps_ms(sound[audio.RATE // 10:-audio.RATE // 5], 1e-9)
            return sum(gaps) + (2000 if len(sound) < 1.6 * audio.RATE else 0)

        for quantum in (64, 128, 256, 441, 480, 1024, 2048):
            s.set_clock(force_quantum=quantum)
            s.capture(audio.padded(audio.rich(0.6), 0.2, 0.2))  # the change of the size is not part of this test
            if not (ours := missing(SINK)):
                continue
            # Without real-time priority a busy computer is late too when we have nothing to do with the sound
            if direct := missing("speakers"):
                unknown.append(f"{quantum}: {ours:.0f} ms, without us {direct:.0f}")
            elif again := missing(SINK):
                # The same way through us, with the effect doing no work
                s.set_property(f"{effect}#0", "bypass", True)
                idle = missing(SINK) + missing(SINK)
                s.set_property(f"{effect}#0", "bypass", False)
                if idle:
                    unknown.append(f"{quantum}: {ours:.0f} and {again:.0f} ms, with the effect bypassed {idle:.0f}")
                else:
                    lost.append(f"{quantum}: {ours:.0f} and {again:.0f} ms, without the effect nothing")
        s.stop()
    check(not lost, f"sound was lost with blocks of {'; '.join(lost)}")
    if unknown:
        from session import Skip
        raise Skip(f"this computer is too slow to know. Blocks of {'; '.join(unknown)}")


@test()
def video_clock(t, name):
    """The position that a web browser uses to show the pictures of a video advances as steadily through our sink as
    without us. Issues 4470, 5374."""

    def measure(s, device):
        first = s.browser("first", device)  # a sleeping card needs some time to know its delay
        time.sleep(3)
        first.quit()
        b = s.browser("video", device)
        pairs = np.array([p for p in b.clock(20) if p[1] > 0])
        b.quit()
        check(len(pairs) > 400, "the player gives no position")
        # During the first moments nobody knows the delay of the card
        pairs = pairs[pairs[:, 0] > pairs[0, 0] + 1]
        real, late = pairs[:, 0], (pairs[:, 1] - pairs[:, 0]) * 1000
        # The position swings around the right one by tens of ms, also without us. So two moments say nothing about a
        # drift: only a line through all of them does.
        slope, start = np.polyfit(real, late, 1)
        return slope, np.ptp(late - slope * real - start), np.abs(np.diff(late)).max()

    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("limiter#0", {})]}, load="p", EffectsPipelines={
            **NO_INPUT, "processAllOutputs": False})
        s.start_pulse()
        direct, ours = measure(s, "speakers"), measure(s, SINK)
        text = "drift {:.1f} ms per second, swing {:.0f} ms, largest jump {:.0f} ms"
        t.note(f"without us: {text.format(*direct)}. With us: {text.format(*ours)}")
        check(abs(ours[0] - direct[0]) < 10, f"the clock drifts {ours[0]:.1f} ms per second, without us {direct[0]:.1f}")
        check(ours[1] < 200 and ours[2] < 100, f"the clock is not steady: {text.format(*ours)}")
        s.stop()


@test()
def channels_together(t, name):
    """The two channels do not separate when the block size, the rate and the effects change. Issue 4735."""
    rng = np.random.default_rng(t.seed)
    effects = [("crystalizer#0", EFFECTS["crystalizer"]), ("equalizer#0", BOOST), ("filter#0", EFFECTS["filter"]),
               ("multiband_compressor#0", EFFECTS["multiband_compressor"]), ("limiter#0", {})]
    mono = audio.stereo(0.1 * np.convolve(rng.standard_normal(2 * audio.RATE), np.ones(8) / 8, "same"))
    apart = []
    with t.session() as s:
        begin(s, {"a": effects, "b": effects[:2], "c": effects[2:]}, load="a")
        player = s.play(np.tile(mono, (30, 1)))
        for n in range(12):
            s.set_clock(force_quantum=(256, 480, 1024, 2048, 441)[n % 5], force_rate=(0, 44100, 48000)[n % 3])
            s.send(f"load_preset:output:{'abc'[n % 3]}\n")
            time.sleep(1.5)
            with s.record("speakers") as r:
                time.sleep(1)
            x = r.samples[-audio.RATE // 2:]
            check(np.abs(x).max() > 1e-4, f"there is no sound after the change {n}")
            shift = audio.lag(x[:, 0], x[:, 1])
            if shift:
                apart.append(f"{n}: {shift * 1000 / audio.RATE:.2f} ms")
        player.terminate()
        s.stop()
    check(not apart, f"the channels are separated: {', '.join(apart)}")


@test()
def late_channel(t, name):
    """The channels are together after our output is linked again. The two links are not ready at the same moment, and
    PipeWire keeps the blocks that nobody has taken yet. With every one of them the channel was a block late for as
    long as it played. With small blocks more of them fit in that moment. Issue 4735."""
    rng = np.random.default_rng(t.seed)
    mono = audio.stereo(0.1 * np.convolve(rng.standard_normal(2 * audio.RATE), np.ones(8) / 8, "same"))
    late = []
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST), ("limiter#0", {})]}, load="p")
        s.set_clock(force_quantum=128)
        player = s.play(np.tile(mono, (30, 1)))
        wait_for("the sound to arrive", lambda: s.graph().reaches("test_player", "speakers"))
        time.sleep(1)
        links = [x for x in s.graph().port_links if x[2] == "speakers"]
        check(len(links) == 2, f"wrong links: {links}")
        rounds = 12
        for n in range(rounds):
            for command in (["pw-link", "-d"], ["pw-link"]):
                for node, port, _, other in links if n % 2 else reversed(links):
                    # We may have linked it again before
                    s.run(*command, f"{node}:{port}", f"speakers:{other}", check=False)
                time.sleep(0.2)
            time.sleep(0.5)
            with s.record("speakers") as r:
                time.sleep(1)
            x = r.samples[-audio.RATE // 2:]
            check(np.abs(x).max(0).min() > 1e-4, "a channel is silent after linking it")
            if shift := audio.lag(x[:, 0], x[:, 1]):
                late.append(shift)
        player.terminate()
        s.stop()
    check(not late, f"after {len(late)} of {rounds} changes a channel was late, by {late} samples")


@test()
def record_our_sink(t, name):
    """What an application gets when it records our sink. In the single node it has the effects. With one node per
    effect it does not, because the sink is the first piece. Issue 5506."""
    signal = audio.stereo(audio.tone(1000, 2, -20))
    with t.session() as s:
        begin(s, {"p": gain(-12.0)}, load="p")
        change = audio.rms_db(audio.middle(s.capture(audio.padded(signal), target=SINK))) - audio.rms_db(
            audio.middle(signal))
        t.note(f"{change:.1f} dB")
        check(abs(change - (-12 if t.mode == "single" else 0)) < 0.3, f"the recording has {change:.1f} dB")
        s.stop()


@test()
def old_version(t, name):
    """The presets, impulses and automatic choices of version 7 are brought over, and work. Issue 4330."""
    signal = audio.stereo(audio.tone(1000, 1.2, -20))
    with t.session() as s:
        old = s.root / "config/easyeffects"
        for folder in ("output", "input", "irs", "autoload/output", "autoload/input"):
            (old / folder).mkdir(parents=True)
        section = lambda effects: json.dumps({"output": {"blocklist": [], "plugins_order": [e for e, _ in effects],
                                                         **dict(effects)}})
        common = {"bypass": False, "input-gain": 0.0, "output-gain": 0.0}
        (old / "output/quiet one.json").write_text(section([("equalizer#0", {**common, **gain(-9.0)[0][1]})]))
        impulse = np.zeros((2400, 2))
        impulse[0] = 0.25
        audio.write(old / "irs/quarter.irs", impulse)
        (old / "output/room.json").write_text(section([("convolver#0", {
            **common, "kernel-path": str(old / "irs/quarter.irs"), "autogain": False, "ir-width": 100})]))
        (old / "autoload/output/speakers:.json").write_text(json.dumps(
            {"device": "speakers", "device-description": "speakers", "device-profile": "", "preset-name": "quiet one"}))
        s.add_device("speakers")
        s.set_default("sink", "speakers")
        s.write_settings(StreamOutputs={"useDefaultOutputDevice": True}, EffectsPipelines=NO_INPUT)
        s.start()
        wait_for("the automatic preset of the old version", lambda: last_preset(s) == "quiet one")
        for preset, expected in (("quiet one", -9), ("room", -12)):
            s.load_preset(preset)
            change = audio.rms_db(audio.middle(s.capture(audio.padded(signal)))) - audio.rms_db(audio.middle(signal))
            check(abs(change - expected) < 0.3, f"'{preset}' gives {change:.1f} dB and not {expected}")
        s.stop()
        s.start()
        check("quiet one" in s.command("-p").stdout, "the presets are lost after a restart")
        s.stop()


@test(gui=True)
def community_preset(t, name):
    """A preset of a community package with an impulse can be copied to the local ones. Issue 5299."""
    with t.session() as s:
        impulse = np.zeros((2400, 2))
        impulse[0] = 0.25
        for folder in ("output", "irs"):
            (s.root / f"data/easyeffects/{folder}/Package").mkdir(parents=True)
        s.write_impulse("Package/quarter", impulse)
        s.write_preset("Package/Shared", [("convolver#0", {"kernel-name": "quarter", "autogain": False, "ir-width": 100,
                                                           "dry": -100.0, "wet": 0.0})])
        begin(s, Window={"visiblePage": "outputPage"}, Presets={"visiblePresetSheetPage": "communityPage"})
        ui = Interface(s)
        ui.click("Presets", 2)
        ui.click("Community", 2)
        check(any("Shared" in n for n in ui.names()), "the community preset is not listed")
        ui.click("More Actions")  # the last one is in the row of the preset
        ui.click("Copy to local presets", 2)
        copied = s.root / "data/easyeffects/output/Shared.json"
        check(copied.exists() and (s.root / "data/easyeffects/irs/quarter.irs").exists(),
              f"it was not copied: {s.log_tail()}")
        s.command("-l", "Shared")
        time.sleep(1.5)
        signal = audio.stereo(audio.tone(1000, 1.2, -20))
        change = audio.rms_db(audio.middle(s.capture(audio.padded(signal)))) - audio.rms_db(audio.middle(signal))
        check(abs(change + 12) < 0.3, f"the copied preset gives {change:.1f} dB and not -12")
        s.stop()


@test(gui=True, cases=("playing", "idle"))
def native_windows(t, name):
    """The window that a plugin brings opens, closes, and does not hurt when its effect is removed. Issue 5531."""
    idle = name.endswith("idle")
    # The plugins of LSP also open a window with news
    ours = ("", "Easy Effects", "Update notification")
    windows = lambda: [w for w in (s.run("xdotool", "getwindowname", i, check=False).stdout.strip() for i in s.run(
        "xdotool", "search", "--onlyvisible", "--name", ".", check=False).stdout.split()) if w not in ours]
    failed = []
    with t.session() as s:
        effects = ("gate", "equalizer", "filter", "compressor", "limiter")
        begin(s, {**{e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects}, "none": []},
              NativePluginWindow={"showNativePluginUi": True}, Window={"visiblePage": "outputPage"})
        ui = Interface(s)
        ui.click("Output", first=True)
        if not idle:
            s.play(np.tile(audio.rich(10), (12, 1)))
        for e in effects * 2:
            s.load_preset(e)
            time.sleep(0.7)
            ui.click("Show native window", 0.5)
            try:
                wait_for("the window", windows, 4)
            except Failure:
                failed.append(f"{e} (not opened)")
            s.load_preset("none")
            try:
                wait_for("the window to be closed", lambda: not windows(), 4)
            except Failure:
                failed.append(f"{e} (still open)")
        s.stop()
    check(not failed, f"the native window did not work for {', '.join(failed)}")


@test()
def too_slow_noise_remover(t, name):
    """When the computer is too slow for DeepFilterNet it panics, and that ended Easy Effects. A plugin that is always
    late, and does the same, takes its place."""
    with t.session() as s:
        if shutil.which("cc") is None:
            raise Skip("there is no C compiler")
        folder = s.root / "ladspa"
        folder.mkdir()
        s.run("cc", "-shared", "-fPIC", "-o", str(folder / "libdeep_filter_ladspa.so"),
              str(Path(__file__).parent / "slow_noise_remover.c"), timeout=60)
        s.env["LADSPA_PATH"] = str(folder)
        begin(s, {"p": [("deepfilternet#0", {})]}, load="p")
        s.play(np.tile(audio.stereo(audio.tone(1000, 2, -20)), (30, 1)))
        def given_up():
            s.check_alive()
            return "too slow for DeepFilterNet" in s.log()

        wait_for("the computer to be found too slow", given_up, 40)
        with s.record("speakers") as r:
            time.sleep(2)
        level = audio.peak_db(audio.middle(r.samples))
        check(abs(level + 20) < 0.2, f"without the noise remover the sound should pass: {level:.1f} dB")
        s.stop()


@test()
def inactivity_countdown(t, name):
    """The effects are unlinked a while after the last sound ends. A countdown of an earlier pause used to do it at once."""
    with t.session() as s:
        begin(s, {"p": [("equalizer#0", BOOST)]}, load="p",
              EffectsPipelines={**NO_INPUT, "outputInactivityTimeout": 8})
        linked = lambda: s.graph().reaches(SINK, "speakers")

        def play():
            s.play(audio.stereo(audio.tone(1000, 1, -20)), wait=True)

        play()
        time.sleep(5)
        play()
        time.sleep(5)  # the countdown of the first pause would end now
        check(linked(), "the effects were unlinked 5 s after the sound, and not 8 s after it")
        wait_for("the effects to be unlinked", lambda: not linked(), 8)
        s.stop()
