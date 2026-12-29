"""What people do with the application every day, and no report was about."""

import json
import shutil
import time
from pathlib import Path

import numpy as np

import audio
from reports import gain
from scenarios import NO_INPUT, OUTPUT, SINK, SOURCE, Interface, begin, last_preset, test
from session import Skip, check, wait_for

SOFA = Path("/usr/share/libmysofa/default.sofa")


@test(cases=("sine", "left", "right", "white", "pink", "silence"))
def test_signals(t, name):
    """The test signals reach the device in the chosen channels, through the effects."""
    kind = name.split(".")[1]
    shape = {"white": 1, "pink": 2, "silence": 3}.get(kind, 0)
    levels = []
    with t.session() as s:
        for db in (0.0, -12.0):
            settings = {"enable": True, "frequency": 1000, "signalType": shape,
                        "channels": {"left": 0, "right": 1}.get(kind, 2)}
            begin(s, {"p": gain(db)}, load="p", EffectsPipelines=NO_INPUT, TestSignals=settings)
            with s.record("speakers") as r:
                time.sleep(3)
            x = r.samples[-2 * audio.RATE:-audio.RATE // 4]
            if kind == "silence":
                check(np.abs(x).max() < 1e-6, "silence has sound")
                s.stop()
                return
            check(len(x) > audio.RATE, "there is no sound")
            levels.append(audio.rms_db(x))
            left, right = (audio.rms_db(x[:, n]) for n in (0, 1))
            if kind in ("left", "right"):
                quiet, loud = (right, left) if kind == "left" else (left, right)
                check(loud > -60 and quiet < -100, f"left {left:.0f} dB, right {right:.0f} dB")
            else:
                check(abs(left - right) < 0.5, f"left {left:.0f} dB, right {right:.0f} dB")
            power = np.abs(np.fft.rfft(x.sum(axis=1) * np.hanning(len(x)))) ** 2
            f = np.fft.rfftfreq(len(x), 1 / audio.RATE)
            octave = lambda c: 10 * np.log10(power[(f > c / 1.414) & (f < c * 1.414)].mean())
            if shape == 0:
                check(abs(f[power.argmax()] - 1000) < 2, f"the tone has {f[power.argmax()]:.0f} Hz")
            else:
                slope = (octave(8000) - octave(250)) / 5  # dB per octave
                t.note(f"{slope:.1f} dB per octave")
                check(abs(slope - (0 if kind == "white" else -3)) < 0.7, f"{kind} noise has {slope:.1f} dB per octave")
            s.stop()
    change = levels[1] - levels[0]
    check(abs(change + 12) < 0.5, f"the effects change the signal by {change:.1f} dB and not -12")


@test()
def sofa_impulse(t, name):
    """An impulse with positions around the head sounds from the chosen side."""
    if not SOFA.exists():
        raise Skip("libmysofa has no example file here")
    sides = {}
    common = {"kernel-name": "head", "autogain": False, "ir-width": 100, "dry": -100.0, "wet": 0.0}
    noise = audio.stereo(0.1 * np.random.default_rng(t.seed).standard_normal(2 * audio.RATE))
    with t.session() as s:
        folder = s.root / "data/easyeffects/irs"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(SOFA, folder / "head.sofa")
        begin(s, {str(a): [("convolver#0", {**common, "sofa": {"azimuth": float(a), "elevation": 0.0, "radius": 1.0}})]
                  for a in (90, 270, 0)})
        for a in (90, 270, 0):
            s.load_preset(str(a))
            time.sleep(1)
            x = audio.middle(s.capture(audio.padded(noise)))
            check(np.abs(x).max() > 1e-4, f"there is no sound from {a} degrees")
            sides[a] = audio.rms_db(x[:, 0]) - audio.rms_db(x[:, 1])
        s.stop()
    t.note(", ".join(f"{a} degrees: left {d:+.1f} dB" for a, d in sides.items()))
    check(sides[90] > 5 and sides[270] < -5 and abs(sides[0]) < 3, f"the sound comes from the wrong side: {sides}")


@test()
def excluded_applications(t, name):
    """A preset brings its list of excluded applications. They play without effects, the others with them."""
    signal = audio.padded(audio.stereo(audio.tone(1000, 2, -20)))
    with t.session() as s:
        begin(s, {"p": gain(-12.0), "all": gain(-12.0)}, EffectsPipelines={**NO_INPUT, "processAllOutputs": True})
        path = s.root / "data/easyeffects/output/p.json"
        preset = json.loads(path.read_text())
        preset["output"]["blocklist"] = ["left_alone"]
        path.write_text(json.dumps(preset))

        def change(player):
            with s.record("speakers") as r:
                s.play(signal, target="speakers", name=player, wait=True)
            return audio.rms_db(audio.middle(r.samples)) - audio.rms_db(audio.middle(signal))

        for preset, player, expected in (("p", "left_alone", 0), ("p", "other", -12), ("all", "left_alone", -12)):
            s.load_preset(preset)
            d = change(player)
            t.note(f"{preset}, {player}: {d:.1f} dB")
            check(abs(d - expected) < 0.5, f"with the preset '{preset}' the player '{player}' has {d:.1f} dB")
        s.stop()


def remember(session, kind, device):
    """Make sure that WirePlumber remembers the device. Whether it takes note by itself depends on who is faster."""
    session.stop_session_manager()
    path = session.root / "state/wireplumber/stream-properties"
    lines, found = [], 0
    for line in path.read_text().splitlines():
        if line.startswith(kind):
            key, value = line.split("=", 1)
            line = f"{key}={json.dumps({**json.loads(value), 'target': device})}"
            found += 1
        lines.append(line)
    check(found, f"WirePlumber has not saved anything about {kind}")
    path.write_text("\n".join(lines) + "\n")
    session.start_session_manager()


@test(cases=("player", "recorder", "input_off", "title"))
def excluded_after_use(t, name):
    """An application that was used with effects is excluded while it is closed. WirePlumber remembers where every
    application was connected to, and it must not come back to us."""
    case = name.split(".")[1]
    playing = case in ("player", "title")
    ours, device = (SINK, "speakers") if playing else (SOURCE, "mic")
    app = "test_app"
    with t.session() as s:
        s.add_device("speakers")
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("sink", "speakers")
        s.set_default("source", "mic")
        sound = s.root / "song.wav"
        audio.write(sound, np.zeros((audio.RATE * 60, 2)))

        def start(first):
            excluded = not first
            entry = f"{app}:a song" if case == "title" else app
            lists = {"blocklist": entry if excluded and case != "input_off" else "",
                     "blocklistUsesMediaName": case == "title"}
            s.write_settings(StreamOutputs={**OUTPUT, **(lists if playing else {})},
                             StreamInputs={} if playing else lists,
                             EffectsPipelines={"enableInputPipeline": first or case != "input_off"})
            s.start()

        def open_app():
            # Without a target, as every normal application
            command = ["pw-play"] if playing else ["pw-record"]
            return s.spawn([*command, "-P", '{ node.name=%s media.name="a song" }' % app,
                            str(sound if playing else s.root / "recording.wav")], app)

        links = lambda: s.graph().targets_of(app) if playing else s.graph().sources_of(app)
        # It has to know the application before we take it, so the application is there first
        p = open_app()
        wait_for("the application to be connected", lambda: links() == [device])
        start(True)
        wait_for("the application to use the effects", lambda: links() == [ours])
        time.sleep(1.5)  # WirePlumber takes note
        p.terminate()
        s.stop()
        remember(s, "Output/Audio" if playing else "Input/Audio", ours)
        s.set_default("sink", "speakers")
        s.set_default("source", "mic")
        start(False)
        for n in range(3):
            p = open_app()
            wait_for(f"the excluded application to be connected to {device}", lambda: links() == [device])
            time.sleep(1.5)
            check(links() == [device], f"the excluded application was moved to {links()}")
            p.terminate()
            wait_for("it to end", lambda: not links())
        s.stop()


@test(gui=True)
def manage_presets(t, name):
    """In the window a preset is created, saved, renamed, loaded and deleted."""
    with t.session() as s:
        folder = s.root / "data/easyeffects/output"
        read = lambda n: json.loads((folder / f"{n}.json").read_text())["output"]
        begin(s, {"start": gain(-6.0)}, load="start", Window={"visiblePage": "outputPage"},
              Presets={"visiblePresetSheetPage": "localPage"})
        ui = Interface(s)
        ui.click("Presets", 2)
        ui.type("<Import preset file", "zz mine")  # the field has no name
        ui.click("Create new preset", 2)
        wait_for("the new preset", (folder / "zz mine.json").exists, 5)
        check(read("zz mine")["equalizer#0"]["output-gain"] == -6.0, "the new preset does not have the settings in use")

        s.set_property("equalizer#0", "outputGain", -9)
        ui.click("More Actions")  # the last one is in the row of the last preset
        ui.click("Save settings to this preset")
        ui.click("OK", 2)
        check(read("zz mine")["equalizer#0"]["output-gain"] == -9.0, "the settings were not saved in the preset")
        check(read("start")["equalizer#0"]["output-gain"] == -6.0, "another preset was changed")

        ui.click("start", 2)
        check(last_preset(s) == "start", f"the preset in use is {last_preset(s)!r}")
        ui.click("More Actions")
        ui.click("Rename this preset")
        ui.type("", "zz other")
        ui.click("Rename", 2)
        check((folder / "zz other.json").exists() and not (folder / "zz mine.json").exists(),
              f"it was not renamed: {[p.name for p in folder.iterdir()]}")
        ui.click("More Actions")
        ui.click("Delete this preset")
        ui.click("OK", 2)
        check([p.name for p in folder.glob("*.json")] == ["start.json"],
              f"the wrong presets are left: {[p.name for p in folder.iterdir()]}")
        s.stop()
