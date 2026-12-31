"""Every control of the interface is operated with the mouse, and the setting that belongs to it has to change."""

import contextlib
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import audio
from actions import EFFECT_PAGE, SOFA, write_path
from scenarios import EFFECTS, OUTPUT, SINK, SOURCE, Interface, begin, last_preset, test
from session import Failure, Skip, check, wait_for

MARK = "INTERFACE-HANDLER"  # see interface_handlers.py. Only the builds for coverage have it
CHOICES = ("check box", "radio button")
BUTTONS = ("button", "push button", "toggle button", "push button menu", "menu item")
# They end the application, open another program or a window for files, or remove what is being tested.
# All of them have a test of their own.
LEAVE = re.compile(r"Quit|Close|(Remove|Delete|Import|Export|About|Add|Copy)\b.*|Show native window|Usage guide|Presets|"
                   r"Share audio|Effects|Output|Input|Players|Recorders|Toggle this effect|Hearing test|Impulses|Combine")

# The effects have lists of presets of their own
LEAVE_THE_PAGE = re.compile(LEAVE.pattern.replace("Presets|", ""))

# The first two bands are enough, the others are made by the same code
REPEATED = re.compile(r"band ([3-9]|\d\d)$")


class Operator:
    def __init__(self, t, s):
        self.t, self.s = t, s
        self.program = subprocess.Popen([sys.executable, str(Path(__file__).parent / "interface.py"), "serve"], env=s.env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        s.processes.append(self.program)
        self.done, self.silent, self.lost, self.worked, self.choices = set(), [], [], 0, 0
        self.position = 0
        self.back = lambda: False  # to show again what a key may have closed
        self.saved = self.settings()

    def ask(self, what=""):
        self.program.stdin.write(what + "\n")
        self.program.stdin.flush()
        return json.loads(self.program.stdout.readline())

    def seen(self):
        """All the texts that can be seen now. Interface.names also has those of lines that a list keeps for later."""
        return {c["name"] for c in self.ask("everything")}

    def controls(self):
        found = self.ask()
        # A spin box is inside of another control that has its name. The same with the combo boxes
        inner = {c["path"].rsplit("/", 1)[0] for c in found if c["role"] in ("spin button", "combo box")}
        found = [c for c in found if c["path"] not in inner]
        # The switch inside of a line that has the name
        lines = [c["box"] for c in found if c["role"] in CHOICES and c["name"]]
        inside = lambda a, b: b[0] <= a[0] and b[1] <= a[1] and a[0] + a[2] <= b[0] + b[2] and a[1] + a[3] <= b[1] + b[3]
        return [c for c in found if c["role"] not in CHOICES or c["name"] or not any(inside(c["box"], b) for b in lines)]

    def key(self, c):
        name = "" if c["role"] in ("combo box", "spin button") else c["name"]
        return c["role"], name, c["around"], c["path"]

    def settings(self):
        """All the settings of the application, as it saves them."""
        found = {}
        for p in (self.s.root / "config").rglob("*rc"):
            group = ""
            for line in p.read_text(errors="replace").splitlines():
                if line.startswith("["):
                    group = line
                elif "=" in line:
                    k, v = line.split("=", 1)
                    found[p.name, group, re.sub(r"\[.*?\]", "", k)] = v
        return found

    def handlers(self):
        """What answered in the interface since the last time."""
        with open(self.s.artifacts / "easyeffects.log", errors="replace") as f:
            f.seek(self.position)
            text = f.read()
            self.position = f.tell()
        return list(dict.fromkeys(re.findall(MARK + r" (\S+:\d+)", text)))

    def changes(self, seconds=1.7):
        """The settings that change after an action."""
        end = time.monotonic() + seconds
        while True:
            now = self.settings()
            if now != self.saved:
                time.sleep(0.05)  # it may be writing another file
                now = self.settings()
                names = {k[2] for k in now.keys() | self.saved.keys() if now.get(k) != self.saved.get(k)}
                self.saved = now
                return sorted(names)
            if time.monotonic() > end:
                return []
            time.sleep(0.05)

    def mouse(self, x, y):
        self.s.run("xdotool", "mousemove", str(int(x)), str(int(y)), "sleep", "0.08", "click", "1")

    def press(self, *keys):
        self.s.run("xdotool", "key", "--delay", "60", *keys)

    def choose(self, c, number=None):
        """Open the list, and take that one of its choices. Without a number the next one, or when it does not say what
        is chosen now, the first one."""
        x, y, w, h = c["box"]
        self.s.run("xdotool", "mousemove", "2", "2", "sleep", "0.4")  # the help of what was operated before may be over it
        before = {self.key(i) for i in self.controls()}
        self.mouse(x + w / 2, y + h / 2)

        def choices():
            return [i for i in self.controls() if i["role"] in ("list item", *BUTTONS) and self.key(i) not in before]

        try:
            found = wait_for(f"the choices of {c['around']!r}", choices, 3)
        except Failure:
            return False
        names = [i["name"] for i in found]
        if number is None:
            number = (names.index(c["name"]) + 1) % len(found) if c["name"] in names else 0
        self.choices = len(found)
        if number < len(found):
            self.act(found[number])
            return True
        self.press("Escape")
        if choices():
            self.mouse(x + w / 2, y + h / 2)
            time.sleep(0.4)
        return False

    def act(self, c):
        x, y, w, h = c["box"]
        if c["role"] == "spin button":
            self.mouse(x + w - 12, y + h * 0.25)
        elif c["role"] == "combo box":
            self.choose(c)
        elif c["role"] == "slider":
            self.mouse(x + w * 0.4, y + h / 2)
        else:
            self.mouse(x + w / 2, y + h / 2)

    def operate(self, c, before=None):
        """Returns the settings that changed. An action without a setting has to change what the window shows."""
        self.act(c)
        changed = self.changes(1.7)
        if not changed and c["role"] == "spin button":  # it was already at the end
            x, y, w, h = c["box"]
            self.mouse(x + w - 12, y + h * 0.75)
            changed = self.changes(1.7)
        elif not changed and c["role"] == "combo box":  # the first one may be what was already chosen
            self.choose(c, 1)
            changed = self.changes(1.7)
        answered = self.handlers()
        seen = changed or not answered or before is None or {self.key(x) for x in self.controls()} == before
        self.t.operated(answered, changed if seen else ["(window)"])
        self.s.check_alive()
        self.worked += bool(changed)
        opened = before is not None and {self.key(x) for x in self.controls()} - before
        if not changed and c["role"] in ("spin button", "combo box", *CHOICES) and not opened:
            self.s.run("import", "-window", "root", str(self.s.artifacts / f"silent{len(self.silent)}.png"), check=False)
            self.silent.append(f"{c['role']} {c['name'] or c['around']!r}")
        return changed

    def usable(self):
        return {self.key(x) for x in self.controls() if x["enabled"]}

    def find(self, key):
        """The control as it is now. It also keeps what else could be used at this moment, because looking takes time."""
        found = [(self.key(x), x) for x in self.controls() if x["enabled"]]
        self.around = {k for k, _ in found}
        return next((x for k, x in found if k == key), None)

    def appeared(self, before, c):
        """What can be used now, and could not before. The list of a combo box does not belong to the page."""
        new = self.usable() - before - self.done
        if c["role"] != "combo box":
            return new
        items = {k for k in new if k[0] == "list item"}
        if items and (x := self.find(min(items, key=lambda k: int(k[3].rsplit("/", 1)[1])))):
            self.act(x)  # it is still open
            time.sleep(0.6)
        return new - items

    def everything(self, depth=0, only=None, area=(0, 0), reopen=None, leave=LEAVE):
        """Operate everything that can be used, and what appears or is enabled because of that."""
        for c in self.controls():
            k = self.key(c)
            if depth == 0 and (c["box"][0] < area[0] or c["box"][1] < area[1]):
                continue
            if k in self.done or not c["enabled"] or (only is not None and k not in only) or c["role"] in ("page tab",):
                continue
            if c["role"] in BUTTONS + CHOICES + ("list item",) and leave.fullmatch(c["name"] or c["around"]):
                continue
            if c["role"] in ("text", "entry") or REPEATED.search(c["name"]):
                continue
            if c["role"] == "list item" and not c["name"] and c["box"][3] > 100:  # a group with other controls inside
                continue
            self.done.add(k)
            # What was operated before may have moved, hidden or disabled it, or closed the menu where it is
            c = self.find(k)
            if c is None and (reopen or self.back)() is not False:
                time.sleep(0.4)
                c = self.find(k)
            if c is None:
                self.lost.append(f"{k[0]} {k[1] or k[2]!r}")
                continue
            before = self.around if c["role"] not in ("spin button", "slider") else None
            changed = self.operate(c, before)
            if before is None:
                continue
            if c["role"] == "combo box":
                time.sleep(0.5)  # the list needs a moment to disappear

            def again(k=k):
                self.back()
                if x := self.find(k):
                    self.act(x)

            deeper = lambda new: self.everything(depth + 1, new, reopen=again if c["role"] in BUTTONS + CHOICES and not changed
                                                 else None, leave=leave)
            new = self.appeared(before, c)
            if new and depth < 3:
                deeper(new)
            if c["role"] == "combo box":  # another choice may show other controls. The long lists never do
                for n in range(1, self.choices if self.choices <= 4 else 0):
                    if not (x := self.find(k)) or not self.choose(x, n):
                        break
                    changed = self.changes()
                    self.t.operated(self.handlers(), changed)
                    time.sleep(0.5)
                    if (new := self.appeared(before, c)) and depth < 3:
                        deeper(new)
            if c["role"] == "combo box" and before - self.usable() - {k} and (x := self.find(k)):
                self.choose(x, 0)  # what the last choice hides is still to be operated
                self.changes()
            if c["role"] in CHOICES and changed:
                self.act(self.find(k) or c)  # as it was, because it may hide or disable other controls
                self.t.operated(self.handlers(), self.changes())
            elif c["role"] in BUTTONS + CHOICES and new & self.usable():
                self.press("Escape")
                time.sleep(0.4)
                if c["role"] in CHOICES and new & self.usable() and (x := self.find(k)):
                    self.act(x)  # the menu does not have the keyboard
                    time.sleep(0.4)
                self.back()

    def finish(self, least):
        self.t.note(f"{self.worked} controls changed a setting")
        if self.lost:
            self.t.note(f"not there anymore: {', '.join(self.lost)}")
        check(len(self.lost) <= 3, f"the page went away, and these could not be operated: {', '.join(self.lost)}")
        check(not self.silent, f"these controls changed nothing: {', '.join(self.silent)}")
        check(self.worked >= least, f"only {self.worked} controls changed something")
        self.s.check_log()


def page(effect, **more):
    return {**EFFECT_PAGE, "Window": {**EFFECT_PAGE["Window"], "width": 1500, "height": 3000,
                                      "databaseAutosaveInterval": 1000}, **more}


@test(modes=("single",), gui=True, cases=tuple([*EFFECTS, "echo_canceller", "level_meter"]))
def operate_effect(t, name):
    """The mouse operates every control of the page of an effect. Each one has to change its setting."""
    effect = name.split(".")[1]
    with t.session(screen="1500x3000") as s:
        if effect == "rnnoise":  # another model to choose from
            (s.root / "data/easyeffects/rnnoise").mkdir(parents=True)
            (s.root / "data/easyeffects/rnnoise/mine.rnnn").write_text("not checked here")
        begin(s, {"p": [(f"{effect}#0", EFFECTS.get(effect, {}))]}, load="p", **page(effect))
        if s.missing_plugin():
            raise Skip("the plugin is not installed")
        time.sleep(2)
        o = Operator(t, s)
        wait_for("the page", lambda: any(c["role"] == "spin button" for c in o.controls()) or effect == "level_meter", 15)
        o.changes(1.5)
        o.handlers()
        o.everything(area=(289, 189), leave=LEAVE_THE_PAGE)  # the list of effects is on the left, and the spectrum above
        o.finish(0 if effect == "level_meter" else 2)
        s.stop()


@test(modes=("single",), gui=True)
def choose_noise_model(t, name):
    """The user can choose a model of their own in Noise Reduction, also the first time, and go back to the standard."""
    with t.session(screen="1500x3000") as s:
        folder = s.root / "data/easyeffects/rnnoise"
        folder.mkdir(parents=True)
        for n in ("mine", "other"):
            (folder / f"{n}.rnnn").write_text("not checked here")
        begin(s, {"p": [("rnnoise#0", {})]}, load="p", **page("rnnoise"))
        ui = Interface(s)
        now = lambda: (s.get_property("rnnoise#0", "useStandardModel"), s.get_property("rnnoise#0", "modelName"))
        check(now()[0] == "true", f"it starts with {now()}")
        ui.click("Use the Standard model", 1.5)
        check(now()[0] == "false", "the standard model can not be disabled, so no other one can be chosen")
        for n in ("mine", "other"):
            ui.click(n, 1)
            check(now() == ("false", n), f"after choosing {n}: {now()}")
        ui.click("Use the Standard model", 1.5)
        check(now() == ("true", "other"), f"back to the standard: {now()}")
        ui.click("Use the Standard model", 1.5)
        ui.click("More Actions", 1)  # of the last model
        ui.click("Delete this model", 1.5)
        check(sorted(p.stem for p in folder.iterdir()) == ["mine"], f"it deleted the wrong one: {list(folder.iterdir())}")
        t.proves("RNNoise: Use the Standard model", "RNNoise.listItemDelegate", "RNNoise: Delete this model")
        s.stop()


PREFERENCES = {"service": "Background Service", "audio": "Audio", "spectrum": "Spectrum Analyzer", "style": "Style",
               "presets": "Presets", "database": "Database", "experimental": "Experimental Features"}


@test(modes=("single",), gui=True, cases=tuple(PREFERENCES))
def operate_preferences(t, name):
    """The mouse operates every preference. Each one has to change its setting."""
    with t.session(screen="1500x3000") as s:
        begin(s, **page(""))
        time.sleep(2)
        o = Operator(t, s)
        ui = Interface(s)
        ui.click("More Actions", first=True)
        ui.click("Preferences", 2.5)

        def enlarge():
            """They are in a window of their own, that is not high enough for all of them."""
            for w in s.run("xdotool", "search", "--onlyvisible", "--name", ".").stdout.split():
                if s.run("xdotool", "getwindowname", w).stdout.strip() != "Easy Effects":
                    s.run("xdotool", "windowsize", w, "1000", "2900", check=False)

        enlarge()
        time.sleep(1)
        chosen = PREFERENCES[name.split(".")[1]]
        ui.click("Audio" if chosen != "Audio" else "Style", 1.5)
        before = {o.key(c) for c in o.controls()}
        ui.click(chosen, 1.5)
        o.changes(1.5)
        o.handlers()

        def back():
            if not any(c["name"] == "Database" for c in o.controls()):
                ui.click("More Actions", first=True)
                ui.click("Preferences", 2)
                enlarge()
                time.sleep(0.7)
                ui.click(chosen, 1)

        o.back = back
        o.everything(1, {o.key(c) for c in o.controls()} - before)
        o.finish({"audio": 15, "spectrum": 15, "style": 6}.get(name.split(".")[1], 2))
        s.stop()


@test(modes=("single",), gui=True, cases=("players", "recorders"))
def operate_streams(t, name):
    """The volume and the mute button of an application in the window change what is heard."""
    playing = name.endswith("players")
    app = "test_player" if playing else "test_recorder"
    with t.session() as s:
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("source", "mic")
        begin(s, EffectsPipelines={"enableInputPipeline": True}, Window={"visiblePage": "outputPage"})
        ui = Interface(s)
        o = Operator(t, s)

        def volume():
            objects = json.loads(s.run("pw-dump").stdout)
            node = next(n for n in objects if (n.get("info", {}).get("props") or {}).get("node.name") == app)
            p = next(x for x in node["info"]["params"]["Props"] if "channelVolumes" in x)
            return p["mute"], round(p["channelVolumes"][0], 3)

        with s.record(SOURCE, monitor=False) if not playing else contextlib.nullcontext():
            if playing:
                s.play(np.tile(audio.stereo(audio.tone(1000, 2, -20)), (60, 1)))
            ui.click("Players" if playing else "Recorders", first=True)
            wait_for("the application", lambda: "Exclude" in ui.names())
            check(volume() == (False, 1.0), f"it starts with {volume()}")
            slider = next(c for c in o.controls() if c["role"] == "slider")
            x, y, w, h = slider["box"]
            o.mouse(x + w / 2, y + h / 2)
            wait_for("another volume", lambda: volume()[1] < 0.9, 5)
            o.mouse(x - 24, y + h / 2)
            wait_for("the application to be mute", lambda: volume()[0], 5)
            if playing:
                with s.record("speakers") as r:
                    time.sleep(1)
                check(audio.peak_db(r.samples) < -100, "it is heard although it is mute")
            o.mouse(x - 24, y + h / 2)
            wait_for("the application to be heard again", lambda: not volume()[0], 5)
        s.stop()


@test(modes=("single",), gui=True)
def pipewire_page(t, name):
    """The PipeWire page shows the modules, the clients and the clock of the server, and plays the test signals."""
    with t.session(screen="1500x3000") as s:
        begin(s, **page(""))
        time.sleep(2)
        o = Operator(t, s)
        ui = Interface(s)
        ui.click("More Actions", first=True)
        before = {o.key(c) for c in o.controls()}
        ui.click("PipeWire", 2)
        for tab in [c for c in o.controls() if o.key(c) not in before]:
            o.operate(tab)
            time.sleep(0.5)
            o.everything(2, {o.key(c) for c in o.controls()} - before)
        t.note(f"{o.worked} controls changed a setting")
        names = " ".join(ui.names())
        s.run("import", "-window", "root", str(s.artifacts / "window.png"), check=False)
        check("libpipewire-module" in names or "wireplumber" in names.lower() or o.worked, "it shows nothing of PipeWire")
        s.check_log()
        s.stop()


@test(modes=("single",), gui=True)
def test_signals(t, name):
    """The test signals sound as chosen in the window: the channel, the waveform and the frequency."""
    with t.session(screen="1500x3000") as s:
        begin(s, **page(""))
        time.sleep(1)
        ui = Interface(s)
        ui.click("More Actions", first=True)
        ui.click("PipeWire", 2)
        ui.click("Test Signal", 1.5)

        def heard():
            time.sleep(0.7)
            with s.record("speakers") as r:
                time.sleep(1.5)
            x = audio.middle(r.samples)
            return x, [audio.rms_db(x[:, c]) for c in (0, 1)]

        def flatness(x):
            """How much of the sound there is in 200-400 Hz, compared with 5000-10000 Hz, in dB for each Hz."""
            power = np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x)))) ** 2
            f = np.fft.rfftfreq(len(x), 1 / 48000)
            return 10 * np.log10(power[(f > 200) & (f < 400)].mean() / power[(f > 5000) & (f < 10000)].mean())

        ui.click("Enabled", 1)
        for channel, on in (("Right", (False, True)), ("Left", (True, False)), ("Both", (True, True))):
            ui.click(channel, 0.5)
            _, level = heard()
            check(tuple(x > -60 for x in level) == on, f"{channel} is heard in left, right with {level} dB")
        ui.click("Silence", 0.5)
        check(max(heard()[1]) < -100, "Silence is heard")
        ui.click("White noise", 0.5)
        x, level = heard()
        check(min(level) > -60 and abs(flatness(x)) < 3, f"White noise: {level} dB, {flatness(x):.1f} dB less treble")
        ui.click("Pink noise", 0.5)
        x, level = heard()
        check(min(level) > -60 and 10 < flatness(x) < 20, f"Pink noise: {level} dB, {flatness(x):.1f} dB less treble")
        ui.click("Sine wave", 0.5)
        o = Operator(t, s)
        spin = next(c for c in o.controls() if c["role"] == "spin button")
        x, y, w, h = spin["box"]
        o.mouse(x + w / 3, y + h / 2)
        s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", "3000")
        s.run("xdotool", "key", "Return")
        x, _ = heard()
        found = np.argmax(np.abs(np.fft.rfft(x[:, 0] * np.hanning(len(x))))) * 48000 / len(x)
        check(abs(found - 3000) < 5, f"3000 Hz are chosen and {found:.0f} are heard")
        ui.click("Enabled", 0.5)
        check(max(heard()[1]) < -100, "it does not end")
        t.proves(*(f"PipeWirePage: {x}" for x in ("Enabled", "Left", "Right", "Both", "Sine wave", "White noise",
                                                  "Pink noise", "Silence", "Frequency")), "PipeWirePage.listItemDelegate")
        s.stop()


@test(modes=("single",), gui=True)
def choose_devices(t, name):
    """The devices that the user chooses in the window are the ones that are used."""
    with t.session(screen="1500x3000") as s:
        s.add_device("mic", "Audio/Source/Virtual")
        s.add_device("mic2", "Audio/Source/Virtual")
        s.add_device("headphones")
        s.set_default("source", "mic")
        begin(s, **{**page(""), "EffectsPipelines": {"enableInputPipeline": True},
                    "StreamOutputs": {**page("")["StreamOutputs"], "useDefaultOutputDevice": True}})
        s.set_default("sink", "speakers")
        s.play(np.tile(audio.stereo(audio.tone(1000, 2, -20)), (60, 1)))
        wait_for("the player", lambda: s.graph().reaches("test_player", "speakers"))
        time.sleep(1)
        ui, o = Interface(s), Operator(t, s)
        ui.click("More Actions", first=True)
        ui.click("PipeWire", 2)

        def choose(number, text):
            combos = sorted((c for c in o.controls() if c["role"] == "combo box"), key=lambda c: c["box"][1])
            x, y, w, h = combos[number]["box"]
            o.mouse(x + w / 2, y + h / 2)
            time.sleep(1)
            ui.click(text, 1)

        ui.click("Use default output", 1)
        choose(1, "headphones")
        wait_for("the headphones", lambda: s.graph().reaches("test_player", "headphones"), 5)
        check(not s.graph().reaches("test_player", "speakers"), "the speakers are still used")
        ui.click("Use default output", 1)
        wait_for("the default device", lambda: s.graph().reaches("test_player", "speakers"), 5)
        with s.record(SOURCE, monitor=False):
            wait_for("the default microphone", lambda: s.graph().reaches("mic", SOURCE), 5)
            ui.click("Use default input", 1)
            choose(0, "mic2")
            wait_for("the other microphone", lambda: s.graph().reaches("mic2", SOURCE), 5)
        t.proves("PipeWirePage: Use default input", "PipeWirePage: Use default output", "PipeWirePage: Name")
        s.stop()


@test(gui=True)
def volume_of_our_sink(t, name):
    """The volume of Easy Effects Sink, as the desktop changes it, is heard only when the user wants that. The switch in
    the preferences changes it at once. With a single node it stopped the application forever."""
    with t.session(screen="1500x3000") as s:
        begin(s, **page(""))
        s.play(np.tile(audio.stereo(audio.tone(1000, 2, -20)), (60, 1)))
        wait_for("the player", lambda: s.graph().reaches("test_player", "speakers"))
        sink = str(s.graph().node(SINK)["id"])

        def heard():
            time.sleep(0.6)
            with s.record("speakers") as r:
                time.sleep(1)
            x = audio.middle(r.samples)
            return [round(audio.peak_db(x[:, c]) + 20, 1) for c in (0, 1)]

        def expect(left, right, what):
            found = heard()
            check(all(abs(a - b) < 0.3 or (a < -80 and b < -80) for a, b in zip(found, (left, right))),
                  f"{what}: {found} dB instead of {left}, {right}")

        def volume(props):
            s.run("pw-cli", "set-param", sink, "Props", props)

        expect(0, 0, "at the start")
        volume("{ channelVolumes: [ 0.5, 0.1 ] }")
        expect(0, 0, "the volume is not to be used")
        ui = Interface(s)
        ui.click("More Actions", first=True)
        ui.click("Preferences", 2)
        for w in s.run("xdotool", "search", "--onlyvisible", "--name", ".").stdout.split():
            if s.run("xdotool", "getwindowname", w).stdout.strip() != "Easy Effects":
                s.run("xdotool", "windowsize", w, "1000", "2900", check=False)
        ui.click("Audio", 1)
        ui.click("Activate monitor channel volumes", 1.5)
        check(s.ask("get_global_bypass\n") == "2", "it does not answer anymore")
        expect(-6, -20, "with another volume")
        volume("{ mute: true }")
        expect(-200, -200, "mute")
        volume("{ mute: false, channelVolumes: [ 1.0, 1.0 ] }")
        expect(0, 0, "with the normal volume")
        volume("{ channelVolumes: [ 0.5, 0.5 ] }")
        ui.click("Activate monitor channel volumes", 1.5)
        expect(0, 0, "it is not to be used again")
        t.proves("PreferencesSheet: Activate monitor channel volumes")
        s.stop()


@test(modes=("single",), gui=True)
def main_buttons(t, name):
    """The buttons of the main window: pages, all the effects on and off, sharing, monitoring and the list of effects."""
    with t.session(screen="1500x3000") as s:
        s.add_device("mic", "Audio/Source/Virtual")
        s.set_default("source", "mic")
        equalizer = ("equalizer#0", EFFECTS["equalizer"])
        begin(s, {"p": [equalizer], "two": [("limiter#0", EFFECTS["limiter"]), equalizer]}, load="p",
              **{**page("equalizer"), "EffectsPipelines": {"enableInputPipeline": True}})
        time.sleep(1.5)
        o = Operator(t, s)

        def press(text, setting, times=1):
            for _ in range(times):
                c = next((c for c in o.controls() if c["name"] == text), None)
                check(c is not None, f"there is no {text!r} in {[c['name'] for c in o.controls()]}")
                changed = o.operate(c)
                check(any(setting in x for x in changed), f"{text} changed {changed}")

        o.changes(1.5)
        o.handlers()
        press("Share audio", "linkToVirtualSource", 2)
        press("Close", "collapsePluginsList")
        collapsed = o.controls()
        button = next(c for c in collapsed if c["name"] == "Close")
        check(button["box"][0] < 100, f"the list is still wide: {button}")
        press("Close", "collapsePluginsList")
        for text, setting in (("Players", "visiblePage"), ("Input", "visiblePage"), ("Recorders", "visiblePage"),
                              ("Input", "visiblePage"), ("Output", "visiblePage"), ("Effects", "bypass"), ("Effects", "bypass")):
            press(text, setting)
        # The line between the list and the effect is dragged, and the list gets wider
        s.load_preset("two")
        time.sleep(1)
        effect = lambda: next(c for c in o.controls() if c["role"] == "page tab" and c["box"][0] > 100)["box"][0]
        start = effect()
        s.run("xdotool", "mousemove", str(start - 1), "1500", "mousedown", "1", "sleep", "0.2", "mousemove", str(start + 30), "1500",
              "sleep", "0.2", "mousemove", str(start + 80), "1500", "sleep", "0.2", "mouseup", "1", "sleep", "0.7")
        t.operated(o.handlers(), ["(window)"])
        check(effect() > start + 30, f"the list was dragged from {start} to {start + 80} and ends at {effect()}")
        o.changes(1.5)
        o.mouse(60, 298)  # the first effect of the list
        changed = o.changes(2)
        t.operated(o.handlers(), changed)
        check("visiblePlugin" in changed, f"the first effect was chosen and {changed} changed")
        press("Input", "visiblePage")
        wait = lambda on: wait_for(f"the monitoring to be {on}", lambda: s.graph().reaches("mic", "speakers") == on, 6)
        press("Input monitoring", "listenToMic")
        wait(True)
        ui = Interface(s)
        ui.click("Set input monitoring volume", 1)
        press("Input monitoring volume", "listenToMicVolume")
        t.operated(o.handlers(), ["(window)"])
        ui.click("Set input monitoring volume", 1)
        press("Input monitoring", "listenToMic")
        wait(False)
        t.proves("PageStreamsEffects: Input monitoring", "Main: Effects", "Main: Output", "Main: Input", "Main: Players",
                 "Main: Recorders", "PageStreamsEffects: Close",
                 "PageStreamsEffects.separatorMouseArea", "DelegatePluginsList.listItemDelegate")
        s.stop()


@test(modes=("single",), gui=True)
def close_dialogs(t, name):
    """The windows of the Convolver and of the hearing test close with each of their buttons, and nothing changes."""
    with t.session(screen="1500x3000") as s:
        noise = np.zeros((4800, 2), np.float32)
        noise[0] = 1
        s.write_impulse("one", noise, 48000)
        begin(s, {"c": [("convolver#0", {"kernel-name": "one"})], "e": [("equalizer#0", EFFECTS["equalizer"])]}, load="c",
              **page("convolver"))
        time.sleep(2)
        ui, o = Interface(s), Operator(t, s)

        def closes(opener, shows, button):
            """The last one with the name of the button is in the dialog, the others are behind it."""
            ui.click(opener, 1.5)
            check(shows in o.seen(), f"{opener} does not show {shows!r}: {o.seen()}")
            c = [c for c in o.controls() if c["name"] == button][-1]
            o.changes(0.5)
            o.mouse(c["box"][0] + c["box"][2] / 2, c["box"][1] + c["box"][3] / 2)
            wait_for(f"{button} to close it", lambda: shows not in o.seen(), 5)
            time.sleep(0.5)
            check(not o.changes(1.5), "closing it changed a setting")
            t.operated(o.handlers(), ["(window)"])

        closes("Impulses", "Import impulse", "Close")
        ui.click("Impulses", 1.5)
        ui.click("More Actions", 1)
        ui.click("Rename this impulse", 1)
        s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", "three")
        ui.click("Cancel", 1)
        names = [p.stem for p in (s.root / "data/easyeffects/irs").iterdir()]
        check(names == ["one"], f"it was cancelled, and there are {names}")
        o.changes(1)
        t.operated(o.handlers(), ["(window)"])
        c = [c for c in o.controls() if c["name"] == "Close"][-1]
        o.mouse(c["box"][0] + c["box"][2] / 2, c["box"][1] + c["box"][3] / 2)
        s.load_preset("e")
        time.sleep(1.5)
        o.changes(1.5)
        for button in ("Close", "Cancel"):
            closes("Hearing test", "Cancel", button)
        t.proves("ConvolverImpulseDialog: Close", "ConvolverImpulseDialog: Cancel", "HearingTestDialog: Close",
                 "HearingTestDialog: Cancel")
        s.stop()


@test(modes=("single",), gui=True)
def sofa_dialog(t, name):
    """The direction that the user writes for a SOFA impulse is where the sound comes from after Apply."""
    if not SOFA.exists():
        raise Skip("libmysofa has no example file here")
    noise = audio.stereo(0.1 * np.random.default_rng(t.seed).standard_normal(2 * audio.RATE))
    with t.session(screen="1500x3000") as s:
        folder = s.root / "data/easyeffects/irs"
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(SOFA, folder / "head.sofa")
        begin(s, {"p": [("convolver#0", {"kernel-name": "head", "autogain": False, "ir-width": 100, "dry": -100.0, "wet": 0.0,
                                         "sofa": {"azimuth": 0.0, "elevation": 0.0, "radius": 1.0}})]}, load="p", **page("convolver"))
        time.sleep(2)
        ui, o = Interface(s), Operator(t, s)

        def left():
            x = audio.middle(s.capture(audio.padded(noise)))
            return audio.rms_db(x[:, 0]) - audio.rms_db(x[:, 1])

        check(abs(left()) < 3, "it does not start in the middle")
        before = o.usable()
        ui.click("SOFA", 1.5)
        spins = [c for c in o.controls() if c["role"] == "spin button" and o.key(c) not in before]
        check(len(spins) == 3, f"there are {len(spins)} numbers and not azimuth, elevation and radius")
        for c, number in zip(spins, (90, 10, None)):
            x, y, w, h = c["box"]
            if number is None:
                changed = o.operate(c)
            else:
                o.mouse(x + w / 3, y + h / 2)
                s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", str(number))
                s.run("xdotool", "key", "Tab")
                changed = o.changes(2.5)
                t.operated(o.handlers(), changed)
            t.note(f"{number}: {changed}")
        ui.click("Apply", 1.5)
        t.operated(o.handlers(), o.changes(2))
        side = left()
        t.note(f"left {side:+.1f} dB")
        check(side > 5, f"from 90 degrees the left side is {side:+.1f} dB louder")
        t.proves("ConvolverSofaDialog: Azimuth", "ConvolverSofaDialog: Apply")
        s.stop()


@test(modes=("single",), gui=True)
def presets_window(t, name):
    """The pages of the presets, loading one from its menu, cancelling a new name, the preset for other devices, closing."""
    with t.session(screen="1500x3000") as s:
        begin(s, {"one": [("equalizer#0", EFFECTS["equalizer"])], "two": []}, load="one",
              **{**page(""), "Presets": {"visiblePresetSheetPage": "localPage"}})
        time.sleep(1.5)
        ui, o = Interface(s), Operator(t, s)
        ui.click("Presets", 2)
        for text in ("Community", "Autoload", "Local"):
            c = next(c for c in o.controls() if c["name"] == text)
            check("visiblePresetSheetPage" in o.operate(c), f"{text} is not shown")
        ui.click("More Actions", 1)  # of the last preset
        check(s.ask("get_last_loaded_preset:output\n") == "one", "another preset is in use")
        ui.click("Load this preset", 1)
        wait_for("the preset", lambda: s.ask("get_last_loaded_preset:output\n") == "two", 5)
        ui.click("More Actions", 1)  # of the last preset
        ui.click("Rename this preset", 1)
        s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", "three")
        ui.click("Cancel", 1)
        names = sorted(p.stem for p in (s.root / "data/easyeffects/output").glob("*.json"))
        check(names == ["one", "two"], f"it was cancelled, and there are {names}")
        ui.click("Autoload", 1.5)
        before = o.usable()
        switch = max((c for c in o.controls() if c["role"] in CHOICES), key=lambda c: c["box"][1])
        o.changes(1.5)  # of what was done before
        changed = o.operate(switch)
        check(any("UsesFallback" in x for x in changed), f"the switch of the preset for other devices changed {changed}")
        combo = max((c for c in o.controls() if c["role"] == "combo box"), key=lambda c: c["box"][1])
        check(o.key(combo) not in before, "the preset for other devices could be chosen while it is off")
        check(any("FallbackPreset" in x for x in o.operate(combo)), "the preset for other devices can not be chosen")
        close = [c for c in o.controls() if c["name"] == "Close"][-1]
        o.operate(close)
        time.sleep(0.7)
        check("Autoload" not in o.seen(), "the window of the presets is still there")
        t.proves("PresetsDialog: Local", "PresetsDialog: Community", "PresetsDialog: Autoload", "PresetsDialog: Close",
                 "PresetsLocalPage: Load this preset", "PresetsLocalPage: Cancel")
        s.stop()


@test(modes=("single",), gui=True)
def tray_menu(t, name):
    """The menu of the tray loads presets of the microphone, clears its lists after asking, and shows the shortcuts."""
    with t.session() as s:
        d = Desktop(s)
        begin(s, {"one": []}, Window={"showTrayIcon": True}, EffectsPipelines={"enableInputPipeline": True})
        folder = s.root / "data/easyeffects/input"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "voice.json").write_text(json.dumps({"input": {"blocklist": [], "plugins_order": []}}))
        ui, o = Interface(s), Operator(t, s)
        s.command("--load-preset", "voice")
        s.load_preset("one")
        menu = lambda: d.ask("tray")["menu"]
        wait_for("the presets in the menu", lambda: "one" in menu() and "voice" in menu(), 8)
        check(d.ask("choose voice"), "the preset of the microphone can not be chosen")
        wait_for("the preset", lambda: s.ask("get_last_loaded_preset:input\n") == "voice", 5)
        for text, preset in (("Input Presets", "voice"), ("Output Presets", "one")):
            for button in ("Cancel", "OK"):
                d.ask(f"choose {text}")
                wait_for("the question", lambda: "Clear List" in o.seen(), 5)
                time.sleep(0.7)
                ui.click(button, 1.5)
                check((preset in menu()) == (button == "Cancel"), f"{button}: the menu has {menu()}")
        d.ask("choose Shortcuts")
        wait_for("the shortcuts", lambda: "Toggle global bypass" in o.seen(), 5)
        t.proves("TrayIcon.instantiatorInputPresets", "TrayIcon: Clear List", "TrayIcon: Input Presets",
                 "TrayIcon: Output Presets", "TrayIcon: Shortcuts")
        s.stop()


@test(modes=("single",), gui=True)
def shortcuts(t, name):
    """The keys of the window do what the list of shortcuts says."""
    with t.session() as s:
        begin(s, **{**page(""), "EffectsPipelines": {"enableInputPipeline": True}})
        if shutil.which("openbox") is None:
            raise Skip("there is no window manager for the full screen")
        s.spawn(["openbox", "--sm-disable"], "openbox")
        o = Operator(t, s)
        visible = lambda: bool(s.run("xdotool", "search", "--onlyvisible", "--name", "Easy Effects", check=False).stdout)
        wait_for("the window", visible)
        time.sleep(2)
        o.mouse(550, 100)  # the window needs to have the keyboard
        o.changes(1.5)
        for keys, setting in (("ctrl+b", "bypass"), ("ctrl+shift+i", "processAllInputs"),
                              ("ctrl+shift+o", "processAllOutputs")):
            for _ in range(2):
                o.press(keys)
                changed = o.changes(2.5)
                check(changed == [setting], f"{keys} changed {changed}")
                t.operated(o.handlers(), changed)
        # xdotool adds Alt to these keys when they are given by their name
        f1, f11 = "67", "95"
        o.press(f1)
        wait_for("the guide in the browser", lambda: "easyeffects" in s.opened(), 5)
        size = lambda: s.run("sh", "-c", "xdotool search --onlyvisible --name 'Easy Effects' getwindowgeometry").stdout
        normal = size()
        o.press(f11)
        wait_for("the full screen", lambda: size() != normal, 4)
        o.press(f11)
        wait_for("the normal window", lambda: size() == normal, 4)
        o.press("ctrl+w")
        wait_for("the window to close", lambda: not visible(), 4)
        check(s.ask("get_global_bypass\n") == "2", "it does not answer without the window")
        s.command()
        wait_for("the window", visible)
        time.sleep(1.5)
        o.mouse(550, 100)
        t.proves(*(f"Main: {k}" for k in ("F1", "F11", "Ctrl+B", "Ctrl+W", "Ctrl+Q", "Ctrl+Shift+I", "Ctrl+Shift+O")))
        o.press("ctrl+q")
        wait_for("the end of the application", lambda: s.app.poll() is not None, 8)


@test(modes=("single",), gui=True)
def main_menu(t, name):
    """The main menu resets the settings after asking, shows the guide, the shortcuts and who made it, and quits."""
    with t.session(screen="1500x3000") as s:
        begin(s, **page(""))
        s.send("global_bypass:1\n")
        ui, bypass = Interface(s), lambda: s.ask("get_global_bypass\n")

        def choose(text, wait=1.5):
            ui.click("More Actions", first=True)
            ui.click(text, wait)

        choose("Shortcuts")
        check("Toggle global bypass" in ui.names(), f"the shortcuts are not shown: {ui.names()}")
        s.run("xdotool", "key", "Escape", "sleep", "1")
        choose("Manual")
        wait_for("the guide in the browser", lambda: "easyeffects" in s.opened(), 5)
        check(bypass() == "1", "the effects are not off")
        choose("Reset")
        ui.click("Cancel", 1)
        check(bypass() == "1", "it was reset although it was cancelled")
        choose("Reset")
        ui.click("OK", 1)
        wait_for("the settings to be reset", lambda: bypass() == "2", 5)
        choose("Quit", 0)
        wait_for("the end of the application", lambda: s.app.poll() is not None, 8)
        s.start()
        time.sleep(2)
        choose("About Easy Effects", 2)
        check(any(n.startswith("Easy Effects 8") for n in ui.names()), f"the version is not shown: {ui.names()}")
        t.proves(*(f"Main: {x}" for x in ("Shortcuts", "Manual", "Reset", "Reset Settings?", "About Easy Effects", "Quit")))


class Desktop:
    """A desktop with a tray and shortcuts that work in every window, see desktop.py."""

    def __init__(self, s):
        try:
            import dbus  # noqa: F401
        except ImportError:
            raise Skip("python3-dbus is not installed") from None
        self.program = subprocess.Popen([sys.executable, str(Path(__file__).parent / "desktop.py")], env=s.env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=open(s.artifacts / "desktop.log", "w"), text=True)
        s.processes.append(self.program)
        check(self.program.stdout.readline().strip() == '"ready"', "the desktop did not start")

    def ask(self, line):
        self.program.stdin.write(line + "\n")
        self.program.stdin.flush()
        return json.loads(self.program.stdout.readline() or "null")


@test(modes=("single",), gui=True)
def global_shortcuts(t, name):
    """The shortcuts of the desktop work, also without a window."""
    with t.session() as s:
        d = Desktop(s)
        begin(s, Window={"xdgGlobalShortcuts": True}, EffectsPipelines={"enableInputPipeline": True})
        wait_for("the shortcuts", lambda: len(d.ask("shortcuts")) == 3)
        s.command("--hide-window")
        for shortcut, question in (("global bypass", "global_bypass"), ("microphone monitoring", "microphone_monitoring"),
                                   ("audio sharing", "audio_sharing")):
            check(shortcut in d.ask("shortcuts"), f"there is no shortcut for {shortcut}")
            state = lambda: s.ask(f"get_{question}\n")
            for wanted in ("1", "2"):
                d.ask(f"press {shortcut}")
                wait_for(f"{shortcut} to be {wanted}", lambda: state() == wanted, 5)
        s.stop()


@test(modes=("single",), gui=True)
def tray_icon(t, name):
    """The icon of the tray shows and hides the window, and its menu loads presets, turns the effects off and quits."""
    with t.session() as s:
        # The desktop looks up the icons by their names, and only an installed application has them where it looks
        shutil.copytree(Path(__file__).parents[3] / "src/contents/icons", s.root / "data/icons/hicolor/scalable/apps")
        d = Desktop(s)
        begin(s, {"one": [], "two": []}, Window={"showTrayIcon": True})
        for p in ("one", "two"):
            s.load_preset(p)
        visible = lambda: bool(s.run("xdotool", "search", "--onlyvisible", "--name", "Easy Effects", check=False).stdout)
        wait_for("the icon", lambda: d.ask("tray"))
        wait_for("the window", visible)
        for shown in (False, True):
            d.ask("activate")
            wait_for(f"the window to be {'shown' if shown else 'hidden'}", lambda: visible() == shown, 5)
        tray = wait_for("the presets in the menu", lambda: (x := d.ask("tray")) and "one" in x["menu"] and x, 5)
        for text in ("one", "two", "speakers", "Active", "Shortcuts", "Manual", "Quit"):
            check(text in tray["menu"], f"{text} is not in the menu: {tray}")
        check(tray["menu"]["Active"] == 1 and "off" not in tray["icon"], f"the effects are not on: {tray}")
        check(d.ask("choose one"), "the preset can not be chosen")
        wait_for("the preset", lambda: s.ask("get_last_loaded_preset:output\n") == "one", 5)
        d.ask("choose Active")
        wait_for("the effects to be off", lambda: s.ask("get_global_bypass\n") == "1", 5)
        wait_for("the other icon", lambda: "off" in d.ask("tray")["icon"], 5)
        d.ask("choose Active")
        wait_for("the effects to be on", lambda: s.ask("get_global_bypass\n") == "2", 5)
        t.proves("TrayIcon.tray", "TrayIcon: Quit", "TrayIcon: Active", "TrayIcon.instantiatorOutputPresets", "TrayIcon: Manual")
        d.ask("choose Manual")
        wait_for("the guide in the browser", lambda: "easyeffects" in s.opened(), 5)
        d.ask("choose Quit")
        wait_for("the end of the application", lambda: s.app.poll() is not None, 8)


@test(modes=("single",), gui=True)
def export_presets(t, name):
    """In the window all the presets are copied to another folder."""
    with t.session() as s:
        begin(s, {"one": [("equalizer#0", EFFECTS["equalizer"])], "two": []}, load="one", Window={"visiblePage": "outputPage"},
              Presets={"visiblePresetSheetPage": "localPage"})
        folder = s.root / "somewhere"
        folder.mkdir()
        ui = Interface(s)
        ui.click("Presets", 2)
        ui.click("Export presets", 1.5)
        write_path(s, s.root)
        ui.click("somewhere", 1)  # this dialog accepts a folder only when it is chosen in the list
        ui.click("Export Presets", 1)
        ours = s.root / "data/easyeffects/output"
        copies = wait_for("the copies", lambda: len(x := sorted(folder.rglob("*.json"))) == 2 and x, 8)
        for c in copies:
            check(c.read_bytes() == (ours / c.name).read_bytes(), f"{c.name} is different")
        t.proves("PresetsLocalPage: Export presets", "PresetsLocalPage.fileDialogExport")
        s.stop()


@test(modes=("single",), gui=True)
def level_meter(t, name):
    """The Level Meter shows the loudness of the sound, and does not change it."""
    with t.session(screen="1500x3000") as s:
        begin(s, {"p": [("level_meter#0", {})]}, load="p", **page(""))
        tone = audio.stereo(audio.tone(1000, 25, -20))
        with s.record("speakers") as r:
            player = s.play(tone)
            time.sleep(8)
            names = Interface(s).names()

        def close(names):
            numbers = [float(x) for n in names for x in re.findall(r"(-\d+(?:\.\d+)?)(?=\D|$)", re.sub("<[^>]*>", " ", n))]
            return [x for x in numbers if abs(x + 20) <= 0.6]

        near = close(names)
        t.note(f"{len(near)} values near -20: {names[-40:]}" if len(near) < 5 else f"{len(near)} values near -20")
        # Both peaks of two channels, and the momentary, short and integrated loudness
        check(len(near) >= 5, f"it does not show -20 where it should: {names}")
        level = audio.peak_db(audio.middle(r.samples))
        check(abs(level + 20) < 0.1, f"the sound changed: {level:.1f} dB")
        player.terminate()
        time.sleep(4)
        o = Operator(t, s)
        o.handlers()
        seen = o.seen()
        check(close(seen), f"the loudness since the start is not kept: {sorted(n for n in seen if re.search(r'-\d', n))[:40]} / {s.log_tail(6)}")
        Interface(s).click("Reset history", 1.5)
        t.operated(o.handlers(), ["(window)"])
        left = close(o.seen())
        check(not left, f"after the reset it still shows {left}: {sorted(n for n in o.seen() if '20' in n)}")
        t.proves("LevelMeter: Reset history")
        s.stop()


@test(gui=True)
def display_after_the_sound(t, name):
    """When the sound ends the spectrum and the levels go down. They used to show the last moment forever."""
    with t.session(screen="1500x1000") as s:
        begin(s, {"p": [("limiter#0", EFFECTS["limiter"])]}, load="p", **page("limiter"))
        ui = Interface(s)

        def levels():
            texts = [re.sub("<[^>]*>", " ", n) for n in ui.names() if "<pre" in n and "dB" in n]
            return [int(x) for n in texts for x in re.findall(r"-?\d+", n)]

        def bars():
            """How many points of the spectrum are green."""
            s.run("import", "-window", "root", "-crop", "1500x120+0+50", "+repage", "-depth", "8", str(s.artifacts / "spectrum.rgb"))
            x = np.fromfile(s.artifacts / "spectrum.rgb", np.uint8).reshape(-1, 3).astype(int)
            return int(((x[:, 1] > 120) & (x[:, 0] < 100)).sum())

        player = s.play(np.tile(audio.stereo(audio.tone(1000, 2, -20)), (30, 1)))
        time.sleep(4)
        during = levels(), bars()
        check(during[0] and min(during[0]) > -40 and during[1] > 50, f"while it plays: {during}")
        player.terminate()
        time.sleep(3)
        after = levels(), bars()
        t.note(f"levels and points of the spectrum: {during}, after the end {after}")
        check(max(after[0]) < -80 and after[1] == 0, f"3 seconds after the end: {after}")
        s.stop()


@test(modes=("single",))
def start_options(t, name):
    """The options that change how it starts: a reset of the settings, more messages and the service mode."""
    with t.session() as s:
        begin(s, {"p": []}, load="p", Window={"enableServiceMode": False})
        s.command("--bypass", "1")
        s.stop()
        s.start("--debug", "--service-mode")
        check(s.ask("get_global_bypass\n") == "1", "the state was lost")
        s.stop()
        check("enableServiceMode=false" not in s.read_settings(), "the service mode was not turned on")
        s.start("--reset")
        wait_for("the settings to be reset", lambda: s.ask("get_global_bypass\n") == "2", 5)
        s.stop()


def streams_setting(s, name, section="StreamOutputs"):
    """A setting of the players, or of the recorders, as it is saved."""
    text = s.read_settings().partition(f"[{section}]")[2].partition("\n[")[0]
    found = re.search(rf"(?m)^{name}(?:\[.*?\])?=(.*)$", text)
    return found[1] if found else ""


@test(gui=True)
def list_of_effects(t, name):
    """The user adds effects from the menu, finds one by its name, turns it off and on, renames it and removes it."""
    with t.session() as s:
        begin(s, {"p": [("filter#0", {})]}, load="p", **{**page(""), "Window": {
            **EFFECT_PAGE["Window"], "databaseAutosaveInterval": 1000}})
        ui = Interface(s)
        plugins = lambda: s.command("-s") and streams_setting(s, "plugins")
        # The Equalizer is the only one that answers to these letters
        ui.click("Add effect", 1.5)
        # Only what can be seen now. The list keeps the lines that it does not show
        o = Operator(t, s)
        offered = lambda: [c["name"] for c in o.controls() if c["name"].startswith("Add ") and c["name"] != "Add effect"]
        many = len(offered())
        ui.type("Search", "equali")
        s.run("xdotool", "key", "Return", "sleep", "1")
        few = offered()
        check(0 < len(few) < many - 3 and all("quali" in n for n in few), f"the search gives {few}")
        ui.click("Add Equalizer", 1.5)
        ui.click("Close", 1)
        wait_for("the new effect", lambda: plugins() == "filter#0,equalizer#0", 6)
        wait_for("it to work", lambda: s.get_property("equalizer#0", "numBands").isdigit(), 6)

        bypass = lambda: s.get_property("equalizer#0", "bypass")
        for wanted in ("true", "false"):
            o.act(max((c for c in o.controls() if c["name"] == "Toggle this effect"), key=lambda c: c["box"][1]))
            wait_for(f"bypass to be {wanted}", lambda: bypass() == wanted, 5)
        row = next(c for c in o.controls() if c["role"] == "list item" and c["box"][1] > 300)
        x, y, w, h = row["box"]
        s.run("xdotool", "mousemove", str(x + w - 51), str(y + h // 2), "click", "1", "sleep", "0.8")
        ui.click("Rename this effect", 1)
        s.run("xdotool", "key", "ctrl+a", "type", "--delay", "40", "My tone")
        s.run("xdotool", "key", "Return", "sleep", "1")
        wait_for("the new name", lambda: "My tone" in ui.names(), 5)
        o.act(max((c for c in o.controls() if c["name"] == "Remove this effect"), key=lambda c: c["box"][1]))
        wait_for("the effect to be removed", lambda: plugins() == "filter#0", 6)
        s.check_log()
        s.stop()


@test(modes=("single",), gui=True)
def excluded_apps_dialog(t, name):
    """In the dialog an application is excluded by its name, and included again."""
    with t.session() as s:
        begin(s, StreamOutputs={**OUTPUT, "visiblePage": "streamsPage"},
              Window={"visiblePage": "outputPage", "databaseAutosaveInterval": 1000})
        ui, listed = Interface(s), lambda: streams_setting(s, "blocklist")
        s.set_default("sink", "speakers")
        ui.click("Players", first=True)
        ui.click("Excluded apps", 1.5)
        fields = [c for c in Operator(t, s).controls() if c["role"] in ("text", "entry")]
        t.note(str(fields))
        box = min(fields, key=lambda c: c["box"][1])["box"]
        s.run("xdotool", "mousemove", str(box[0] + 60), str(box[1] + box[3] // 2), "click", "1", "sleep", "0.4",
              "type", "--delay", "40", "private_player")
        ui.click("Add to excluded applications", 1)
        wait_for("the application in the list", lambda: listed() == "private_player", 6)
        sound = s.root / "silence.wav"
        audio.write(sound, np.zeros((audio.RATE * 60, 2)))
        s.spawn(["pw-play", "-P", "{ node.name=private_player }", str(sound)], "private_player")
        wait_for("it to play without effects", lambda: s.graph().targets_of("private_player") == ["speakers"])
        time.sleep(1)
        ui.click("More Actions", 1)  # the last one is in the row of the application
        ui.click("Remove this app", 1)
        ui.click("OK", 1)
        wait_for("the empty list", lambda: listed() == "", 6)
        wait_for("it to play with effects", lambda: s.graph().targets_of("private_player") == [SINK])
        s.stop()


@test(modes=("single",), gui=True, cases=("local", "community", "impulses"))
def search_lists(t, name):
    """The search field of a list leaves only what has the text in its name."""
    kind = name.split(".")[1]
    with t.session() as s:
        for n in ("bright", "dark", "warm"):
            if kind == "community":
                (s.root / "data/easyeffects/output/Package").mkdir(parents=True, exist_ok=True)
                s.write_preset(f"Package/{n}", [])
            elif kind == "local":
                s.write_preset(n, [])
            else:
                s.write_impulse(n, np.full((480, 2), 0.1))
        begin(s, {"p": [("convolver#0", {})]} if kind == "impulses" else {}, load="p" if kind == "impulses" else None,
              **EFFECT_PAGE, Presets={"visiblePresetSheetPage": f"{kind}Page"} if kind != "impulses" else {})
        ui = Interface(s)
        ui.click("Impulses" if kind == "impulses" else "Presets", 2)
        o = Operator(t, s)

        def shown():
            """A list keeps the lines that it hides, with their old place. So only the names in the right places count."""
            places = {}
            for c in o.ask("everything"):
                if c["name"] in ("bright", "dark", "warm") and c["role"] in ("label", "list item"):
                    places[c["name"]] = c["box"][1]
            return places

        if kind == "community":
            ui.click("Community", 1)
            ui.click("Refresh", 1)
        rows = sorted(wait_for("the whole list", lambda: len(x := shown()) == 3 and x, 5).values())
        for text, wanted in (("ar", {"dark", "warm"}), ("DARK", {"dark"}), ("", {"bright", "dark", "warm"})):
            ui.type("Search", text) if text else s.run("xdotool", "key", "ctrl+a", "BackSpace")
            s.run("xdotool", "key", "Return", "sleep", "0.7")
            places = shown()
            check([places.get(n) for n in sorted(wanted)] == rows[:len(wanted)], f"{text!r} finds {places}, in {rows}")
        if kind == "community":
            ui.click("dark", 1.5)
            check(last_preset(s) == "dark", f"the preset was not loaded, it is {last_preset(s)!r}")
        s.check_log()
        s.stop()


NATIVE = [e for e in EFFECTS if (Path(__file__).parents[3] / "src/contents/ui").exists() and "Show native window" in next(
    (p.read_text() for p in (Path(__file__).parents[3] / "src/contents/ui").glob("*.qml")
     if p.stem.lower() == e.replace("_", "")), "")]


@test(modes=("single",), gui=True, cases=("1", "2", "3"))
def every_native_window(t, name):
    """The button of each effect opens the window of its plugin."""
    failed = []
    with t.session() as s:
        effects = NATIVE[int(name[-1]) - 1::3]
        if not effects:
            raise Skip("the source code is not here")
        begin(s, {**{e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects}, "none": []}, **{
            **EFFECT_PAGE, "NativePluginWindow": {"showNativePluginUi": True},
            "Window": {**EFFECT_PAGE["Window"], "width": 1100, "height": 800}})
        ui = Interface(s)
        ours = ("", "Easy Effects", "Update notification")
        windows = lambda: [w for w in (s.run("xdotool", "getwindowname", i, check=False).stdout.strip() for i in s.run(
            "xdotool", "search", "--onlyvisible", "--name", ".", check=False).stdout.split()) if w not in ours]
        for e in effects:
            s.load_preset(e)
            time.sleep(1)
            ui.click("Show native window", 0.5)
            try:
                wait_for("the window", windows, 6)
            except Failure:
                failed.append(e)
                s.run("import", "-window", "root", str(s.artifacts / f"{e}.png"), check=False)
            s.load_preset("none")
            wait_for("the window to close", lambda: not windows(), 6)
        t.proves(*(f"{''.join(x.capitalize() for x in e.split('_'))}: Show native window" for e in effects if e not in failed))
        s.stop()
    check(not failed, f"no window for {', '.join(failed)}")


@test(modes=("single",), gui=True)
def calf_windows(t, name):
    """Windows of the Calf plugins are opened and closed many times. While one is hidden our timers can run, and they once
    waited forever for the function that was hiding it."""
    with t.session() as s:
        effects = ("bass_enhancer", "deesser", "exciter")
        begin(s, {**{e: [(f"{e}#0", EFFECTS.get(e, {}))] for e in effects}, "none": []}, **{
            **EFFECT_PAGE, "NativePluginWindow": {"showNativePluginUi": True, "lv2uiUpdateFrequency": 60}})
        ui = Interface(s)
        for n in range(12):
            s.load_preset(effects[n % 3])
            ui.click("Show native window", 0.6)
            s.load_preset("none")
            check(s.ask("get_global_bypass\n") == "2", f"it does not answer after {n + 1} windows")
        s.stop()
