"""What people do with the application every day, and no report was about."""

import json
import os
import shutil
import time
from pathlib import Path

import numpy as np

import audio
from reports import gain
from scenarios import EFFECTS, NO_INPUT, OUTPUT, SINK, SOURCE, Interface, begin, last_preset, test
from session import Failure, Skip, SoundCard, check, wait_for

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
        ui.type("New preset name", "zz mine")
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


def write_path(s, path):
    """Write in the bar at the top of the file dialog, and accept it."""
    s.run("xdotool", "sleep", "1", "key", "ctrl+l", "sleep", "0.5", "type", "--delay", "30", str(path))
    s.run("xdotool", "sleep", "0.3", "key", "Return", "sleep", "1")


EFFECT_PAGE = {"Window": {"visiblePage": "outputPage"},
               "StreamOutputs": {**OUTPUT, "visiblePage": "pluginsPage"}}


@test(gui=True)
def equalizer_buttons(t, name):
    """The equalizer imports and exports Equalizer APO files, and its other buttons do what they say."""
    with t.session() as s:
        begin(s, {"p": gain(0.0)}, load="p", **EFFECT_PAGE)
        ui = Interface(s)
        number = lambda n: float(s.get_property("equalizer#0", n))

        def bands(side="left"):
            count = int(number("numBands"))
            return [(round(number(f"{side}:band{n}Frequency"), 1), round(number(f"{side}:band{n}Gain"), 1))
                    for n in range(count)]

        def button(text):
            ui.click("More Actions")
            ui.click(text, 1.5)

        def expect(what, *wanted):
            try:
                wait_for(what, lambda: all(bands(side) == list(wanted) for side in ("left", "right")), 5)
            except Failure:
                raise Failure(f"{what}: {bands()} and {bands('right')} instead of {wanted}") from None

        first = s.root / "first.txt"
        first.write_text("Preamp: -3 dB\nFilter 1: ON PK Fc 2000 Hz Gain 5 dB Q 1.0\n"
                         "Filter 2: ON PK Fc 300 Hz Gain -4 dB Q 1.0\nFilter 3: ON LSC Fc 90 Hz Gain 2 dB Q 0.7\n")
        button("Import APO")
        write_path(s, first)
        expect("the imported bands", (2000, 5), (300, -4), (90, 2))
        check(number("inputGain") == -3, "the preamp was not imported")

        button("Sort bands")
        expect("the bands in order", (90, 2), (300, -4), (2000, 5))

        button("Export APO")
        write_path(s, s.root)
        ui.type(">File name", "second.txt")
        ui.click("Save", 1.5)
        second = wait_for("the exported file", lambda: (s.root / "second.txt").exists()
                          and (s.root / "second.txt").read_text(), 5)
        t.note(second.replace("\n", "; "))

        button("Flat response")
        expect("the flat response", (90, 0), (300, 0), (2000, 0))

        button("Import APO")
        write_path(s, s.root / "second.txt")
        expect("the bands that were exported", (90, 2), (300, -4), (2000, 5))
        check(number("inputGain") == -3, "the preamp was not exported")

        button("Calculate frequencies")
        wait_for("new frequencies", lambda: bands()[0][0] != 90, 5)
        f = [x[0] for x in bands()]
        check(bands() == bands("right"), f"the channels are different: {bands()} and {bands('right')}")
        check(abs(f[1] / f[0] - 10) < 0.1 and abs(f[2] / f[1] - 10) < 0.1, f"wrong frequencies: {f}")

        (s.root / "graphic.txt").write_text("GraphicEQ: 100 -2; 1000 3; 8000 -1")
        button("Import APO (GraphicEQ)")
        write_path(s, s.root / "graphic.txt")
        expect("the bands of the graphic equalizer", (100, -2), (1000, 3), (8000, -1))
        s.check_log()
        s.stop()


@test(gui=True)
def manage_impulses(t, name):
    """In the window an impulse is imported, chosen, combined with another one, and renamed."""
    with t.session() as s:
        folder = s.root / "data/easyeffects/irs"
        echo = np.zeros((4800, 2), np.float32)
        echo[0], echo[480] = 0.5, 0.25
        begin(s, {"p": [("convolver#0", {})]}, load="p", **EFFECT_PAGE)
        slower = np.zeros((4410, 2), np.float32)
        slower[0], slower[441] = 0.5, 0.25  # the same echo, for another rate
        s.write_impulse("b other", slower, 44100)
        audio.write(s.root / "a echo.wav", echo)
        shutil.move(s.root / "a echo.wav", s.root / "a echo.irs")
        ui = Interface(s)
        ui.click("Impulses", 1.5)
        ui.click("Import impulse")
        write_path(s, s.root / "a echo.irs")
        wait_for("the imported file", (folder / "a echo.irs").exists, 5)
        wait_for("it in the list", lambda: "a echo" in ui.names(), 5)
        ui.click("a echo", 1.5)
        wait_for("it in use", lambda: s.get_property("convolver#0", "kernelName") == "a echo", 5)
        s.run("xdotool", "key", "Escape")
        time.sleep(1)

        def combine(result, second=None):
            ui.click("Combine", 1.5)
            if second:
                ui.click("a echo", 1.0)  # the last one on the screen is the second list
                ui.click(second, 1.0)
            ui.type("Output Impulse Name", result)
            ui.click("Combine", 1.5)
            path = folder / f"{result}.irs"
            started = time.monotonic()
            # The version for coverage is not optimised and all its CPUs count in the same place
            wait_for(f"the combination {result}", path.exists, 90)
            t.note(f"{result} took {time.monotonic() - started:.0f} s")
            time.sleep(0.5)
            s.run("xdotool", "key", "Escape")
            time.sleep(1)
            return audio.read(path)

        for result, second in (("twice", None), ("mixed", "b other")):
            x = combine(result, second)
            # The change of rate spreads the peaks a little
            values = [float(x[max(0, n - 40):n + 40, 0].sum()) for n in (0, 480, 960)]
            values = [round(v / values[0], 2) for v in values]
            t.note(f"{result}: {values}")
            check(np.allclose(values, [1, 1, 0.25], atol=0.1), f"{result}: the echoes are wrong: {values}")
            check(np.abs(x[:, 0] - x[:, 1]).max() < 1e-5, "the channels are different")
        s.check_log()
        s.stop()


@test(gui=True)
def rename_impulse(t, name):
    """An impulse gets exactly the name that was written, never replaces another one, and can be deleted."""
    with t.session() as s:
        folder = s.root / "data/easyeffects/irs"
        begin(s, {"p": [("convolver#0", {"kernel-name": "room"})]}, load="p", **EFFECT_PAGE)
        for n, file in enumerate(("other", "room")):
            s.write_impulse(file, np.full((480, 2), 0.1 * (n + 1)))
        content = {f.stem: f.read_bytes() for f in folder.glob("*.irs")}
        files = lambda: sorted(f.name for f in folder.iterdir())
        ui = Interface(s)
        ui.click("Impulses", 1.5)

        def rename(new):
            ui.click("More Actions", 1.0)  # the last one is that of the last impulse
            ui.click("Rename this impulse", 1.0)
            s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", new)
            time.sleep(0.5)
            ui.click("Rename", 2)

        rename("room 2.5")
        check(files() == ["other.irs", "room 2.5.irs"], f"after the name 'room 2.5' the files are {files()}")
        check(s.get_property("convolver#0", "kernelName") == "room 2.5", "the effect lost its impulse")
        rename("other")
        check(len(files()) == 2 and (folder / "other.irs").read_bytes() == content["other"],
              f"another impulse was replaced: {files()}")
        s.check_alive()
        ui.click("More Actions", 1.0)
        ui.click("Delete this impulse", 1.0)
        ui.click("OK", 1.5)
        check(files() == ["other.irs"], f"after deleting the last one the files are {files()}")
        s.check_log()
        s.stop()


@test(gui=True, cases=("rename_impulse", "delete_impulse", "rename_preset", "delete_preset"))
def read_only_folder(t, name):
    """Files that cannot be changed, for example because root made them, do not end the application."""
    action, what = name.split(".")[1].split("_")
    if os.geteuid() == 0:
        raise Skip("root can change every file")
    with t.session() as s:
        begin(s, {"p": gain(0.0) if what == "preset" else [("convolver#0", {})]}, load="p", **EFFECT_PAGE)
        s.write_impulse("room", np.full((480, 2), 0.1))
        folder = s.root / "data/easyeffects" / {"impulse": "irs", "preset": "output"}[what]
        before = sorted(f.name for f in folder.iterdir())
        folder.chmod(0o555)
        try:
            ui = Interface(s)
            ui.click("Impulses" if what == "impulse" else "Presets", 2)
            ui.click("More Actions", 1.0)
            ui.click(f"{action.capitalize()} this {what}", 1.0)
            if action == "rename":
                s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", "new name")
                time.sleep(0.5)
            ui.click("Rename" if action == "rename" else "OK", 2)
            s.check_alive()
            check(sorted(f.name for f in folder.iterdir()) == before, "the files have changed")
            check(bool(s.command("-p").stdout), "it does not answer")
        finally:
            folder.chmod(0o755)
        s.stop()


@test(cases=("output", "input", "irs", "rnnoise", "autoload", "everything"))
def deleted_folder(t, name):
    """The folders of the presets can be deleted or replaced while the application runs, and new files are found."""
    kind = name.split(".")[1]
    with t.session() as s:
        begin(s, {"p": gain(-6.0)}, load="p")
        data = s.root / "data/easyeffects"
        folder = data if kind == "everything" else data / kind
        for n in range(2):
            shutil.rmtree(folder)
            time.sleep(2.5)
            s.check_alive()
            check(folder.is_dir(), "the folder was not created again")
        s.write_preset("new", gain(-12.0))
        wait_for("the new preset in the list", lambda: "new" in s.command("-p").stdout, 5)
        s.load_preset("new")
        # Restoring a backup: the folder is replaced by another one
        backup = s.root / "backup"
        shutil.copytree(folder, backup)
        shutil.rmtree(folder)
        backup.rename(folder)
        time.sleep(2.5)
        check(not (folder / "backup").exists(), "the backup went to the wrong place")
        s.write_preset("newest", gain(-3.0))
        wait_for("the newest preset in the list", lambda: "newest" in s.command("-p").stdout, 5)
        s.check_alive()
        s.stop()


@test(gui=True)
def manage_autoload(t, name):
    """In the window a preset is assigned to a device, it is loaded when the device is used, and removed again."""
    with t.session() as s:
        s.add_device("headset")
        s.add_device("speakers")
        s.set_default("sink", "speakers")
        begin(s, {"p": gain(-6.0), "q": gain(-3.0)}, load="p", Window={"visiblePage": "outputPage"},
              StreamOutputs={"useDefaultOutputDevice": True}, Presets={"visiblePresetSheetPage": "autoloadPage"})
        folder = s.root / "data/easyeffects/autoload/output"
        ui = Interface(s)
        ui.click("Presets", 2)
        ui.click("Autoload", 1.5)
        ui.click("headset")  # the first one of the list
        ui.click("speakers", 1.5)
        # The state of the devices changes while the user is choosing the preset
        s.play(audio.stereo(audio.tone(500, 0.5)), wait=True)
        time.sleep(1)
        ui.click("Create", 1.5)
        files = wait_for("the file of the profile", lambda: list(folder.glob("*.json")), 5)
        profile = json.loads(files[0].read_text())
        t.note(str(profile))
        check((profile["device"], profile["preset-name"]) == ("speakers", "p"), f"wrong profile: {profile}")

        s.set_default("sink", "headset")
        time.sleep(1)
        s.load_preset("q")
        s.set_default("sink", "speakers")
        wait_for("the preset of the device", lambda: last_preset(s) == "p")

        if "Autoload" not in ui.names():  # the window was drawn again with the new preset
            ui.click("Presets", 2)
            ui.click("Autoload", 1.5)
        ui.click("Remove this autoload preset", 1.5)
        wait_for("the profile to be deleted", lambda: not list(folder.glob("*.json")), 5)
        s.set_default("sink", "headset")
        time.sleep(1)
        s.load_preset("q")
        s.set_default("sink", "speakers")
        time.sleep(2)
        check(last_preset(s) == "q", "a preset was loaded without a profile")
        s.check_log()
        s.stop()


@test(gui=True)
def import_preset(t, name):
    """In the window a preset from another place is imported. A file that is not a preset is refused."""
    with t.session() as s:
        begin(s, {"p": gain(-6.0)}, load="p", Window={"visiblePage": "outputPage"},
              Presets={"visiblePresetSheetPage": "localPage"})
        folder = s.root / "data/easyeffects/output"
        shutil.copy(folder / "p.json", s.root / "from a friend.json")
        (s.root / "nonsense.json").write_text('{"music": [1, 2')
        ui = Interface(s)
        ui.click("Presets", 2)
        ui.click("Import preset file")
        write_path(s, s.root / "from a friend.json")
        wait_for("the imported preset", (folder / "from a friend.json").exists, 5)
        s.load_preset("from a friend")
        if "Import preset file" not in ui.names():
            ui.click("Presets", 2)
        ui.click("Import preset file")
        write_path(s, s.root / "nonsense.json")
        time.sleep(1)
        s.check_alive()
        check(not (folder / "nonsense.json").exists(), "a file that is not a preset was imported")
        s.stop()


@test(gui=True)
def import_noise_model(t, name):
    """In the window a noise model is imported. Choosing the one that is already there does no harm."""
    with t.session() as s:
        (s.root / "my model.rnnn").write_text("not checked here")
        begin(s, {"p": [("rnnoise#0", {})]}, load="p", **EFFECT_PAGE)
        folder = s.root / "data/easyeffects/rnnoise"
        ui = Interface(s)
        for path in (s.root / "my model.rnnn", folder / "my model.rnnn"):
            ui.click("Import model")
            write_path(s, path)
            wait_for("the model in our folder", (folder / "my model.rnnn").exists, 5)
            time.sleep(1)
            s.check_alive()
        check((folder / "my model.rnnn").read_text() == "not checked here", "the model was damaged")
        s.stop()


@test(cases=("output", "input", "restart", "other_part", "unplugged", "quickly"))
def headphones(t, name):
    """Speakers and headphones on the same card have their own presets, that are loaded when the plug is used."""
    kind = name.split(".")[1]
    way = "input" if kind == "input" else "output"
    device, media_class = ("mic", "Audio/Source/Virtual") if way == "input" else ("analog", "Audio/Sink")
    with t.session() as s:
        s.add_device("speakers")
        card = SoundCard(s)
        direction = "in" if way == "input" else "out"
        plug = lambda what, part=0: card.route(f"analog-{what.lower()}", what, direction, part)
        plug("Speakers")
        s.add_device(device, media_class, card)
        for preset, db in (("for speakers", -6.0), ("for headphones", -9.0), ("fallback", -3.0)):
            s.write_preset(preset, gain(db), way)
        s.write_autoload(device, "for speakers", way, "Speakers")
        s.write_autoload(device, "for headphones", way, "Headphones")
        fallback = {f"{way}AutoloadingUsesFallback": True, f"{way}AutoloadingFallbackPreset": "fallback"}
        settings = {"StreamOutputs": {**OUTPUT, "outputDevice": "speakers" if way == "input" else device},
                    "StreamInputs": {"inputDevice": "mic", "useDefaultInputDevice": False},
                    "EffectsPipelines": {"enableInputPipeline": way == "input"}, "Window": fallback}
        s.write_settings(**settings)
        s.start()

        def expect(preset, why):
            try:
                wait_for(why, lambda: last_preset(s, way) == preset, 6)
            except Failure:
                raise Failure(f"{why}: the preset is {last_preset(s, way)!r} and not {preset!r}") from None
            time.sleep(1.5)
            check(last_preset(s, way) == preset, f"{why}: later the preset changed to {last_preset(s, way)!r}")

        expect("for speakers", "after the start")
        if kind in ("output", "input"):
            for _ in range(3):
                plug("Headphones")
                expect("for headphones", "with the headphones")
                plug("Speakers")
                expect("for speakers", "without the headphones")
            plug("Line")
            expect("fallback", "with something that has no preset")
        elif kind == "restart":
            for what in ("Headphones", "Speakers", "Headphones"):
                s.stop()
                plug(what)
                s.start()
                expect(f"for {what.lower()}", f"after a start with the {what.lower()}")
        elif kind == "other_part":  # for example the digital output of the same card
            s.add_device("digital", "Audio/Sink", card, 1)
            plug("Headphones", 1)
            expect("for speakers", "when another part of the card changes")
            plug("Headphones")
            expect("for headphones", "with the headphones")
        elif kind == "unplugged":  # the whole card leaves, like one with USB
            for _ in range(2):
                s.remove_device(device)
                card.unplug()
                time.sleep(1)
                card = SoundCard(s)
                plug("Headphones")
                s.add_device(device, media_class, card)
                expect("for headphones", "after the card came back")
        elif kind == "quickly":  # a bad contact
            for n in range(15):
                plug("Headphones" if n % 2 == 0 else "Speakers")
                time.sleep(0.05)
            expect("for headphones", "after many quick changes")
        s.check_log()
        s.stop()


@test(gui=True, cases=("mid", "side", "left", "right"))
def equalizer_one_channel(t, name):
    """With separate channels, the files of Equalizer APO are read into the visible channel, and written from it."""
    chosen = name.split(".")[1]
    effect, sides, view, split = {
        True: ("midside_equalizer", ("mid", "side"), "viewMidChannel", "Split mid/side"),
        False: ("equalizer", ("left", "right"), "viewLeftChannel", "Split channels")}[chosen in ("mid", "side")]
    other = sides[1 - sides.index(chosen)]
    with t.session() as s:
        # The buttons of the channels are further down in the page, so the window has to be higher
        begin(s, {"p": [(f"{effect}#0", EFFECTS[effect])]}, load="p",
              **{**EFFECT_PAGE, "Window": {**EFFECT_PAGE["Window"], "width": 1100, "height": 800}})
        ui = Interface(s)
        number = lambda n: float(s.get_property(f"{effect}#0", n))

        def bands(side):
            return [(round(number(f"{side}:band{n}Frequency"), 1), round(number(f"{side}:band{n}Gain"), 1))
                    for n in range(int(number("numBands")))]

        def button(text):
            ui.click("More Actions")
            ui.click(text, 1.5)

        def expect(what, wanted, side=chosen):
            try:
                wait_for(what, lambda: bands(side)[:len(wanted)] == wanted, 5)
            except Failure:
                raise Failure(f"{what}: {side} has {bands(side)[:len(wanted)]} instead of {wanted}") from None

        # Without separate channels both get the same
        (s.root / "graphic.txt").write_text("GraphicEQ: 1000 3; 100 -2; 8000 -1")
        button("Import APO (GraphicEQ)")
        write_path(s, s.root / "graphic.txt")
        for side in sides:
            expect("the bands of the graphic equalizer", [(1000, 3), (100, -2), (8000, -1)], side)
        button("Sort bands")
        for side in sides:
            expect("the bands in order", [(100, -2), (1000, 3), (8000, -1)], side)

        button(split)
        wait_for("separate channels", lambda: s.get_property(f"{effect}#0", "splitChannels") == "true", 5)
        if chosen == sides[1]:
            ui.click(f"{chosen.capitalize()} channel", 1.0)
            wait_for("the other channel", lambda: s.get_property(f"{effect}#0", view) == "false", 5)
        before = bands(other)

        (s.root / "first.txt").write_text("Preamp: -3 dB\nFilter 1: ON PK Fc 2000 Hz Gain 5 dB Q 1.0\n"
                                          "Filter 2: ON LSC Fc 90 Hz Gain 2 dB Q 0.7\n")
        button("Import APO")
        write_path(s, s.root / "first.txt")
        expect("the imported bands", [(2000, 5), (90, 2)])
        check(bands(other) == before, f"the {other} channel has changed: {bands(other)} and before {before}")

        button("Export APO")
        write_path(s, s.root)
        ui.type(">File name", "second.txt")
        ui.click("Save", 1.5)
        text = wait_for("the exported file", lambda: (s.root / "second.txt").exists()
                        and (s.root / "second.txt").read_text(), 5)
        t.note(text.replace("\n", "; "))
        check("2000" in text and "90" in text and "8000" not in text, f"another channel was exported: {text}")

        button("Sort bands")
        wait_for("the bands in order", lambda: sorted(bands(chosen)) == bands(chosen), 5)
        button("Flat response")
        for side in sides:
            wait_for(f"the flat response of {side}", lambda: not any(g for _, g in bands(side)), 5)
        button("Calculate frequencies")
        wait_for("the same frequencies", lambda: bands(sides[0]) == bands(sides[1]), 5)
        s.check_log()
        s.stop()


@test(gui=True)
def hearing_test(t, name):
    """The hearing test plays the right tones in the right ear, and makes an equalizer from the answers."""
    frequencies = (250, 500, 1000, 2000, 4000, 8000)
    with t.session() as s:
        begin(s, {"p": gain(0.0)}, load="p", **EFFECT_PAGE)
        ui = Interface(s)
        ui.click("More Actions")
        ui.click("Hearing test", 1.5)
        ui.click("I am using headphones")
        ui.click("Start test", 1.5)
        wrong = []
        for ear in (0, 1):
            for f in frequencies:
                # The right ear hears the two last ones less, so they need a louder tone
                level = -50 if ear and f >= 4000 else -60
                if level != -60:
                    ui.type("Tone level", str(level))
                    s.run("xdotool", "key", "Return")
                with s.record("speakers") as r:
                    ui.click("Play tone", 1.2)
                x = audio.trim(r.samples, 1e-4)
                x = x[len(x) // 4:len(x) * 3 // 4]
                heard = [audio.level_at(x[:, c], f) if len(x) > 4800 else -240 for c in (0, 1)]
                # The generator makes its tones at half of the full scale. Only the differences between answers matter
                if abs(heard[ear] - (level - 6)) > 1 or heard[1 - ear] > -100:
                    wrong.append(f"{f} Hz at {level} dB for ear {ear}: {heard[0]:.0f} and {heard[1]:.0f} dB")
                ui.click("Record threshold", 0.7)
        check(not wrong, "; ".join(wrong))
        ui.click("Apply personalized EQ", 1.5)
        value = lambda n: float(s.get_property("equalizer#0", n))
        gains = {side: [round(value(f"{side}:band{n}Gain"), 1) for n in range(6)] for side in ("left", "right")}
        t.note(f"{gains}, input {value('inputGain')} dB")
        check(int(value("numBands")) == 6, "the equalizer has another number of bands")
        check([round(value(f"left:band{n}Frequency")) for n in range(6)] == list(frequencies), "wrong frequencies")
        check(gains["left"] == [0.0] * 6 and gains["right"][:4] == [0.0] * 4 and gains["right"][4] == gains["right"][5] > 0,
              f"the gains do not fit the answers: {gains}")
        # After the test the music is heard again
        out = s.capture(audio.padded(audio.stereo(audio.tone(1000, 1, -20))))
        check(audio.rms_db(audio.middle(out)) > -60, "nothing is heard after the test")
        s.check_log()
        s.stop()


@test(gui=True, cases=("players", "recorders", "program", "title"))
def exclude_in_the_window(t, name):
    """The user excludes an application and includes it again. Also when it is in the list by the name of its program, or
    when the titles count and only its name is in the list."""
    case, app = name.split(".")[1], "test_app"
    playing = case != "recorders"
    ours, device = (SINK, "speakers") if playing else (SOURCE, "mic")
    section = "StreamOutputs" if playing else "StreamInputs"
    # How the list is at the start, and whether that excludes the application
    entry, excluded = {"program": ("pw-play", True), "title": (app, True)}.get(case, ("", False))
    with t.session() as s:
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("source", "mic")
        lists = {"blocklist": entry, "blocklistUsesMediaName": case == "title",
                 "showBlocklistedApps": True}
        begin(s, **{section: {**(OUTPUT if playing else {}), **lists}, "EffectsPipelines": {"enableInputPipeline": True}})
        s.set_default("sink", "speakers")
        sound = s.root / "song.wav"
        audio.write(sound, np.zeros((audio.RATE * 120, 2)))
        s.spawn(["pw-play" if playing else "pw-record", "-P",
                 '{ node.name=%s media.name="a song" application.process.binary=pw-play }' % app,
                 str(sound if playing else s.root / "recording.wav")], app)
        links = lambda: s.graph().targets_of(app) if playing else s.graph().sources_of(app)
        wait_for("the application", lambda: links() == [device if excluded else ours])
        ui = Interface(s)
        ui.click("Players" if playing else "Recorders", first=True)
        for n in range(4):
            excluded = not excluded
            ui.click("Exclude")
            wait_for(f"click {n + 1} to {'exclude' if excluded else 'include'} the application",
                     lambda: links() == [device if excluded else ours])
            time.sleep(1)
            check(links() == [device if excluded else ours], f"it was moved to {links()}")
        s.stop()


@test(gui=True)
def start_at_login(t, name):
    """The preference writes the file that starts us with the session, and removes it."""
    with t.session() as s:
        begin(s)
        files = lambda: list((s.root / "config/autostart").glob("*.desktop"))
        ui = Interface(s)
        ui.click("More Actions")
        ui.click("Preferences", 2.5)
        ui.click("Background Service")
        ui.click("Autostart on login")
        wait_for("the file", files)
        wait_for("its command", lambda: "Exec=easyeffects --hide-window --service-mode\n" in files()[0].read_text())
        ui.click("Enable service mode")
        wait_for("the new command", lambda: "Exec=easyeffects --hide-window\n" in files()[0].read_text())
        if shutil.which("desktop-file-validate"):
            s.run("desktop-file-validate", str(files()[0]))
        ui.click("Autostart on login")
        wait_for("the file to be removed", lambda: not files())
        s.stop()


AUTOGAIN_REFERENCES = ('Momentary', 'Shortterm', 'Integrated', 'Geometric Mean (MSI)', 'Geometric Mean (MS)', 'Geometric Mean (MI)', 'Geometric Mean (SI)')


@test()
def autogain_references(t, name):
    """Every way to measure the loudness brings a quiet and a loud sound to the same target."""
    with t.session() as s:
        begin(s, {"none": [], **{str(n): [("autogain#0", {"target": -20.0, "reference": r, "maximum-history": 6})]
                                 for n, r in enumerate(AUTOGAIN_REFERENCES)}})
        wrong = []
        for n, reference in enumerate(AUTOGAIN_REFERENCES):
            for level in (-32, -12):
                s.load_preset("none")
                s.load_preset(str(n))
                out = s.capture(audio.stereo(audio.tone(1000, 5, level)))
                # A tone of 1 kHz in both channels has the loudness of its peaks, 3 dB above this
                heard = audio.rms_db(audio.middle(out)[-audio.RATE:]) + 3
                if abs(heard + 20) > 1:
                    wrong.append(f"{reference}, {level} dB: {heard:.1f} dB")
        check(not wrong, "; ".join(wrong))
        s.stop()


@test(gui=True)
def autogain_reset(t, name):
    """The button forgets the loudness of what played before, and the sound goes on."""
    with t.session() as s:
        begin(s, {"p": [("autogain#0", {"target": -20.0, "reference": "Integrated", "maximum-history": 600})]}, load="p")
        ui = Interface(s)
        ui.click("Output", first=True)
        s.play(np.concatenate([audio.stereo(audio.tone(1000, 10, -8)), audio.stereo(audio.tone(1000, 60, -30))]))
        time.sleep(14)

        def heard():
            with s.record("speakers") as r:
                time.sleep(1.5)
            return audio.rms_db(r.samples[-audio.RATE:]) + 3

        before = heard()
        ui.click("Reset history")
        time.sleep(5)
        after = heard()
        t.note(f"{before:.1f} dB before, {after:.1f} dB after")
        check(before < -30, f"the loud part was already forgotten: {before:.1f} dB")
        check(abs(after + 20) < 1, f"the target of -20 dB is not reached: {after:.1f} dB")
        s.stop()
