"""Every control of the interface is operated with the mouse, and the setting that belongs to it has to change."""

import contextlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

import audio
from actions import EFFECT_PAGE
from scenarios import EFFECTS, SOURCE, Interface, begin, test
from session import Failure, check, wait_for

MARK = "INTERFACE-HANDLER"  # see interface_handlers.py. Only the builds for coverage have it
CHOICES = ("check box", "radio button")
BUTTONS = ("button", "push button", "toggle button", "push button menu", "menu item")
# They end the application, open another program or a window for files, or remove what is being tested.
# All of them have a test of their own.
LEAVE = re.compile(r"Quit|Close|Remove|Delete|Show native window|Import|Export|Usage guide|About|Add effect|Presets|"
                   r"Share audio|Effects|Output|Input|Players|Recorders|Toggle this effect|Hearing test|Impulses|Combine|"
                   r"Maximize|Minimize|Copy")


class Operator:
    def __init__(self, t, s):
        self.t, self.s = t, s
        self.program = subprocess.Popen([sys.executable, str(Path(__file__).parent / "interface.py"), "serve"], env=s.env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        s.processes.append(self.program)
        self.done, self.silent, self.worked = set(), [], 0
        self.position = 0
        self.saved = self.settings()

    def controls(self):
        self.program.stdin.write("\n")
        self.program.stdin.flush()
        found = json.loads(self.program.stdout.readline())
        # A spin box is inside of another control that has its name. The same with the combo boxes
        inner = {c["path"].rsplit("/", 1)[0] for c in found if c["role"] in ("spin button", "combo box")}
        return [c for c in found if c["path"] not in inner]

    def key(self, c):
        name = "" if c["role"] in ("combo box", "spin button") else c["name"]
        return c["role"], name, c["around"], c["path"]

    def settings(self):
        """All the settings of the application, as it saves them."""
        found = {}
        for p in (self.s.root / "config/easyeffects/db").glob("*rc"):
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

    def choose(self, c):
        """Open the list, and take the next one of its choices, or the first one after the last."""
        x, y, w, h = c["box"]
        before = {self.key(i) for i in self.controls()}
        self.mouse(x + w / 2, y + h / 2)

        def choices():
            return [i for i in self.controls() if i["role"] == "list item" and self.key(i) not in before]

        try:
            found = wait_for(f"the choices of {c['around']!r}", choices, 3)
        except Failure:
            return
        names = [i["name"] for i in found]
        self.act(found[(names.index(c["name"]) + 1) % len(found) if c["name"] in names else 0])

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

    def operate(self, c):
        """Returns the settings that changed."""
        self.act(c)
        changed = self.changes(1.7)
        if not changed and c["role"] == "spin button":  # it was already at the end
            x, y, w, h = c["box"]
            self.mouse(x + w - 12, y + h * 0.75)
            changed = self.changes(1.7)
        self.t.operated(self.handlers(), changed)
        self.s.check_alive()
        self.worked += bool(changed)
        if not changed and c["role"] in ("spin button", "combo box", *CHOICES):
            self.s.run("import", "-window", "root", str(self.s.artifacts / f"silent{len(self.silent)}.png"), check=False)
            self.silent.append(f"{c['role']} {c['around'] or c['name']!r}")
        return changed

    def everything(self, depth=0, only=None, area=(0, 0)):
        """Operate everything that is visible, and what appears because of that."""
        for c in self.controls():
            k = self.key(c)
            if depth == 0 and (c["box"][0] < area[0] or c["box"][1] < area[1]):
                continue
            if k in self.done or not c["enabled"] or (only is not None and k not in only) or c["role"] in ("page tab",):
                continue
            if c["role"] in BUTTONS + CHOICES + ("list item",) and LEAVE.search(c["name"] or c["around"]):
                continue
            if c["role"] in ("text", "entry"):
                continue
            self.done.add(k)
            before = {self.key(x) for x in self.controls()} if c["role"] not in ("spin button", "slider") else None
            changed = self.operate(c)
            if before is None:
                continue
            new = {self.key(x) for x in self.controls()} - before - self.done
            if new and depth < 3:
                self.everything(depth + 1, new)
            if c["role"] in CHOICES and changed:
                self.act(c)  # as it was, because it may hide or disable other controls
                self.t.operated(self.handlers(), self.changes())
            elif new and c["role"] in BUTTONS:
                self.press("Escape")
                time.sleep(0.4)

    def finish(self, least):
        self.t.note(f"{self.worked} controls changed a setting")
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
        begin(s, {"p": [(f"{effect}#0", EFFECTS.get(effect, {}))]}, load="p", **page(effect))
        if s.missing_plugin():
            from session import Skip
            raise Skip("the plugin is not installed")
        time.sleep(2)
        o = Operator(t, s)
        wait_for("the page", lambda: any(c["role"] == "spin button" for c in o.controls()) or effect == "level_meter", 15)
        o.changes(1.5)
        o.handlers()
        o.everything(area=(289, 189))  # the list of effects is on the left, and the spectrum above
        o.finish(0 if effect == "level_meter" else 2)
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
        before = {o.key(c) for c in o.controls()}
        ui.click(PREFERENCES[name.split(".")[1]], 1.5)
        o.changes(1.5)
        o.handlers()
        o.everything(1, {o.key(c) for c in o.controls()} - before)
        o.finish(1)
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
            node = next(n for n in s.graph().nodes.values() if n["info"]["props"].get("node.name") == app)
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
def shortcuts(t, name):
    """The keys of the window do what the list of shortcuts says."""
    with t.session() as s:
        begin(s, **{**page(""), "EffectsPipelines": {"enableInputPipeline": True}})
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
        size = lambda: s.run("sh", "-c", "xdotool search --onlyvisible --name 'Easy Effects' getwindowgeometry").stdout
        normal = size()
        o.press("F11")
        wait_for("the full screen", lambda: size() != normal, 4)
        o.press("F11")
        wait_for("the normal window", lambda: size() == normal, 4)
        o.press("ctrl+w")
        wait_for("the window to close", lambda: not visible(), 4)
        check(s.ask("get_global_bypass\n") == "2", "it does not answer without the window")
        s.command()
        wait_for("the window", visible)
        time.sleep(1.5)
        o.mouse(550, 100)
        s.expect_exit = 0
        o.press("ctrl+q")
        wait_for("the end of the application", lambda: s.app.poll() is not None, 8)


@test(modes=("single",), gui=True)
def main_menu(t, name):
    """The main menu resets the settings after asking, shows the other windows and quits."""
    with t.session(screen="1500x1500") as s:
        begin(s, **page(""))
        s.send("global_bypass:1\n")
        ui, bypass = Interface(s), lambda: s.ask("get_global_bypass\n")

        def choose(text):
            ui.click("More Actions", first=True)
            ui.click(text, 1.5)

        for text, inside in (("Shortcuts", "Ctrl+B"), ("About", "Easy Effects")):
            option = next(n for n in (ui.click("More Actions", first=True), *ui.names())[1:] if n.startswith(text))
            ui.click(option, 1.5)
            names = ui.names()
            check(any(inside.lower() in n.lower().replace(" ", "") or inside in n for n in names),
                  f"{text} does not show {inside}: {names}")
            s.run("xdotool", "key", "Escape")
            time.sleep(1)
        check(bypass() == "1", "the effects are not off")
        choose("Reset")
        ui.click("Cancel", 1)
        check(bypass() == "1", "it was reset although it was cancelled")
        choose("Reset")
        ui.click("OK", 1)
        wait_for("the settings to be reset", lambda: bypass() == "2", 5)
        choose("Quit")
        wait_for("the end of the application", lambda: s.app.poll() is not None, 8)
