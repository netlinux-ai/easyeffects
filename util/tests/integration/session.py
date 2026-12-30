"""A private audio session that runs Easy Effects without touching the user's one.

Every Session has its own PipeWire, WirePlumber, D-Bus bus, home folders and
virtual sound devices. Nothing is shared with the desktop where the tests run.
"""

import contextlib
import functools
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import audio

SINK = "easyeffects_sink"
SOURCE = "easyeffects_source"

DBUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:path={path}</listen>
  {services}
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

# Messages that always mean a defect, no matter what the test was doing.
FORBIDDEN = re.compile(
    r"TypeError|ReferenceError|Type \w+ unavailable|Cannot assign to non-existent property"
    r"|ERROR: AddressSanitizer|heap-use-after-free|double free|corrupted size"
)


class Failure(AssertionError):
    """A check did not pass."""


class Skip(Exception):
    """The test cannot run here."""


def check(condition, message):
    if not condition:
        raise Failure(message)


def wait_for(what, condition, timeout=10.0, interval=0.1):
    """Poll until condition returns something true, and return it."""
    end = time.monotonic() + timeout
    while True:
        value = condition()
        if value:
            return value
        if time.monotonic() > end:
            raise Failure(f"timeout after {timeout:g} s waiting for {what}")
        time.sleep(interval)


@functools.cache
def private_memory():
    """LSP plugins share memory, with a lock, among all the programs of the user. Without this a session can stop
    another one, or an application that the user is running."""
    command = ["bwrap", "--dev-bind", "/", "/", "--tmpfs", "/dev/shm", "--die-with-parent", "--"]
    try:
        works = subprocess.run([*command, "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        works = False
    return command if works else []


class Session:
    def __init__(self, binary, workdir, artifacts, mode="nodes", gui=False, screen="1100x800"):
        self.binary = str(binary)
        self.mode = mode
        self.gui = gui
        self.screen = screen
        self.artifacts = Path(artifacts)
        self.artifacts.mkdir(parents=True, exist_ok=True)
        self.processes = []
        self.app = None
        self.expect_exit = 0
        self.root = Path(tempfile.mkdtemp(prefix="s", dir=workdir))
        # Unix socket paths have a limit of 108 characters
        check(len(str(self.root)) < 80, f"the work directory path is too long: {self.root}")

        for d in ("run", "config", "data", "cache", "state"):
            (self.root / d).mkdir(mode=0o700)

        env = {k: v for k, v in os.environ.items()
               if k in ("PATH", "HOME", "USER", "LV2_PATH", "LADSPA_PATH", "LD_LIBRARY_PATH", "GCOV_PREFIX")}
        env.update(
            LC_ALL="C.UTF-8",
            XDG_RUNTIME_DIR=str(self.root / "run"),
            PIPEWIRE_RUNTIME_DIR=str(self.root / "run"),
            XDG_CONFIG_HOME=str(self.root / "config"),
            XDG_CONFIG_DIRS=str(self.root / "no-system-config"),
            XDG_DATA_HOME=str(self.root / "data"),
            XDG_CACHE_HOME=str(self.root / "cache"),
            XDG_STATE_HOME=str(self.root / "state"),
            PULSE_SERVER=f"unix:{self.root}/run/none",
            DBUS_SESSION_BUS_ADDRESS=f"unix:path={self.root}/run/bus",
            LIBGL_ALWAYS_SOFTWARE="1",
            QT_FORCE_STDERR_LOGGING="1",  # some builds of Qt send the log to the system journal
            EE_SINGLE_NODE="1" if mode == "single" else "0",
            ASAN_OPTIONS=f"detect_leaks=0:new_delete_type_mismatch=0:log_path={self.artifacts}/asan",
        )
        if not gui:
            env["QT_QPA_PLATFORM"] = "offscreen"
        self.env = env

    # Life cycle

    def __enter__(self):
        try:
            self._start_services()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, kind, value, traceback):
        # An application that hangs survives the program that gives it its private memory
        inside = [self.app_pid()] if self.app is not None and self.app.poll() is None else []
        if kind is not None and inside and os.environ.get("EE_DEBUGGER"):
            # What every thread was doing when the test failed. For example EE_DEBUGGER="sudo -n gdb"
            with open(self.artifacts / "threads.txt", "w") as f:
                subprocess.run([*os.environ["EE_DEBUGGER"].split(), "-p", str(inside[0]), "-batch", "-ex",
                                "thread apply all backtrace 60"], stdin=subprocess.DEVNULL, stdout=f,
                               stderr=subprocess.DEVNULL, check=False)
        if kind is not None and "DISPLAY" in self.env and shutil.which("import"):
            with contextlib.suppress(subprocess.TimeoutExpired):  # the window of an application that hangs can block it
                subprocess.run(["import", "-window", "root", str(self.artifacts / "failed.png")], env=self.env, timeout=10,
                               capture_output=True, check=False)
        try:
            for p in reversed(self.processes):
                if p.poll() is None:
                    p.terminate()
            for p in reversed(self.processes):
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            for pid in inside:
                command = Path(f"/proc/{pid}/cmdline")
                if command.exists() and self.binary.encode() in command.read_bytes():
                    os.kill(pid, signal.SIGKILL)
        finally:
            self._end_the_rest()
            shutil.rmtree(self.root, ignore_errors=True)
            check(not self.root.exists() or kind is not None, f"something is left in {self.root}")

    def _end_the_rest(self):
        """The application saves its settings while it ends, and D-Bus starts programs that nobody waits for. Whoever has
        our environment must be gone before the files are removed. Otherwise they write them again."""
        mark = f"XDG_RUNTIME_DIR={self.root}/run".encode()

        def alive():
            found = []
            for p in Path("/proc").glob("[0-9]*/environ"):
                try:
                    if mark in p.read_bytes().split(b"\0"):
                        found.append(int(p.parent.name))
                except OSError:  # it ended, or it belongs to another user
                    pass
            return found

        for sent in (None, signal.SIGTERM, signal.SIGKILL):
            for pid in alive() if sent else ():
                try:
                    os.kill(pid, sent)
                except ProcessLookupError:
                    pass
            end = time.monotonic() + 3
            while alive():
                if time.monotonic() > end:
                    break
                time.sleep(0.05)
            else:
                return

    def _start_services(self):
        if self.gui:
            self._start_display()

        services = "<standard_session_servicedirs/>" if self.gui else ""
        config = self.root / "dbus.conf"
        config.write_text(DBUS_CONFIG.format(path=self.root / "run/bus", services=services))
        self.spawn(["dbus-daemon", f"--config-file={config}", "--nofork"], "dbus")
        wait_for("the D-Bus socket", (self.root / "run/bus").exists)

        self.start_pipewire()

    def start_pipewire(self):
        self.pipewire = self.spawn(["pipewire"], "pipewire")
        wait_for("the PipeWire socket", (self.root / "run/pipewire-0").exists)
        self.start_session_manager()

    def start_session_manager(self):
        # The policy profile links streams but does not look for real hardware
        self.wireplumber = self.spawn(["wireplumber", "-p", "policy"], "wireplumber")
        wait_for("the session manager", lambda: "default" in self.run("pw-metadata", check=False).stdout, 15)

    def stop_session_manager(self):
        self.wireplumber.terminate()
        self.wireplumber.wait(5)

    def restart_session_manager(self, pause=0.0):
        self.stop_session_manager()
        time.sleep(pause)
        self.start_session_manager()

    def _start_display(self):
        for tool in ("Xvfb", "xdotool"):
            if shutil.which(tool) is None:
                raise Skip(f"{tool} is not installed")
        read, write = os.pipe()
        self.spawn(["Xvfb", "-displayfd", str(write), "-screen", "0", f"{self.screen}x24", "-nolisten", "tcp"], "xvfb",
                   pass_fds=[write])
        os.close(write)
        with os.fdopen(read) as f:
            number = f.readline().strip()
        check(number, "Xvfb did not start")
        browser = self.root / "bin/xdg-open"
        browser.parent.mkdir()
        browser.write_text(f'#!/bin/sh\necho "$1" >> {self.root}/opened\n')
        browser.chmod(0o755)
        self.env["PATH"] = f"{browser.parent}:{self.env['PATH']}"
        self.env.update(DISPLAY=f":{number}", QT_QPA_PLATFORM="xcb", QT_LINUX_ACCESSIBILITY_ALWAYS_ON="1")

    def spawn(self, command, log, **kwargs):
        with open(self.artifacts / f"{log}.log", "ab") as f:
            p = subprocess.Popen(command, env=self.env, stdin=subprocess.DEVNULL, stdout=f, stderr=f, **kwargs)
        self.processes.append(p)
        return p

    def run(self, *command, check=True, timeout=15):
        try:
            r = subprocess.run(command, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Failure(f"no answer in {timeout} s to: {' '.join(map(str, command))}") from None
        if check and r.returncode != 0:
            raise Failure(f"{' '.join(command)} returned {r.returncode}: {r.stderr.strip()[-300:]}")
        return r

    # Sound devices

    def add_device(self, name, media_class="Audio/Sink", card=None, card_device=0):
        # The monitor carries exactly what is played. So recordings are bit exact.
        more = f"device.id={card.id} card.profile.device={card_device}" if card else ""
        self.run("pw-cli", "create-node", "adapter",
                 "{ factory.name=support.null-audio-sink node.name=%s node.description=%s media.class=%s "
                 "object.linger=true audio.position=[FL FR] monitor.passthrough=true %s }"
                 % (name, name, media_class, more))
        wait_for(f"the device {name}", lambda: len(self.graph().ports(name)) >= 4)

    def remove_device(self, name):
        self.run("pw-cli", "destroy", str(self.graph().node(name)["id"]))
        wait_for(f"the removal of {name}", lambda: name not in self.graph().nodes)

    def set_default(self, kind, name):
        self.run("pw-metadata", "0", f"default.configured.audio.{kind}", json.dumps({"name": name}),
                 "Spa:String:JSON")

    def default(self, kind):
        """The device that the session manager has chosen, that may not be the one that was asked for."""
        text = self.run("pw-metadata", "0", f"default.audio.{kind}").stdout
        found = re.search(r'value:\'\{\s*"name":\s*"([^"]*)"', text)
        return found and found[1]

    def set_clock(self, **values):
        for key, value in values.items():
            self.run("pw-metadata", "-n", "settings", "0", f"clock.{key.replace('_', '-')}", str(value))

    def graph(self):
        for _ in range(5):
            try:
                return Graph(json.loads(self.run("pw-dump").stdout))
            except json.JSONDecodeError:  # an object changed while it was printed
                time.sleep(0.1)
        raise Failure("pw-dump does not give valid output")

    # Easy Effects

    def write_settings(self, **groups):
        path = self.root / "config/easyeffects/db/easyeffectsrc"
        path.parent.mkdir(parents=True, exist_ok=True)
        text = ""
        for group, values in groups.items():
            text += f"[{group}]\n"
            for k, v in values.items():
                text += f"{k}={str(v).lower() if isinstance(v, bool) else v}\n"
            text += "\n"
        path.write_text(text)

    def read_settings(self):
        return (self.root / "config/easyeffects/db/easyeffectsrc").read_text()

    def write_preset(self, name, effects, kind="output"):
        """effects is a list of (instance name, parameters), in pipeline order."""
        section = {"blocklist": [], "plugins_order": [e[0] for e in effects]}
        for instance, parameters in effects:
            section[instance] = {"bypass": False, "input-gain": 0.0, "output-gain": 0.0, **parameters}
        folder = self.root / f"data/easyeffects/{kind}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({kind: section}))

    def write_autoload(self, device, preset, kind="output", route=""):
        """Load a preset when this device is selected. Virtual devices do not have a route."""
        folder = self.root / f"data/easyeffects/autoload/{kind}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{device}:{route}.json").write_text(json.dumps(
            {"device": device, "device-description": device, "device-profile": route, "preset-name": preset}))

    def write_impulse(self, name, samples, rate=audio.RATE):
        folder = self.root / "data/easyeffects/irs"
        folder.mkdir(parents=True, exist_ok=True)
        audio.write(folder / f"{name}.irs", samples, rate)

    def start(self, *options, wait=True):
        self.app = self.spawn([*private_memory(), self.binary, *(options or ["--debug"])], "easyeffects")
        if wait:
            wait_for("the Easy Effects sink", self.ready, 30)
        return self.app

    def ready(self):
        self.check_alive()
        return (self.root / "run/EasyEffectsServer").exists() and len(self.graph().ports(SINK)) >= 4

    def app_pid(self):
        """The process of Easy Effects, that may be a child of the one that we started."""
        children = Path(f"/proc/{self.app.pid}/task/{self.app.pid}/children").read_text().split()
        return int(children[0]) if private_memory() and children else self.app.pid

    def check_alive(self):
        code = self.app.poll()
        if code is not None and private_memory() and code > 128:
            code = 128 - code  # how it tells that a signal ended the program
        if code is not None:
            name = signal.Signals(-code).name if code < 0 else code
            raise Failure(f"Easy Effects ended unexpectedly ({name}): {self.log_tail()}")

    def log(self):
        return (self.artifacts / "easyeffects.log").read_text(errors="replace")

    def log_tail(self, lines=4):
        return " / ".join(self.log().strip().splitlines()[-lines:])[-500:]

    def command(self, *arguments, check=True):
        """Send a command to the running instance through the command line."""
        return self.run(self.binary, *arguments, check=check)

    def load_preset(self, name, kind="output"):
        before = self.log().count(f"/{name}.json")
        self.command("-l", name)

        def loaded():
            self.check_alive()
            return self.log().count(f"/{name}.json") > before or "parsing error" in self.log()

        wait_for(f"the preset {name}", loaded)
        check("parsing error" not in self.log(), f"the preset {name} is not valid")
        if self.gui:
            self.command()  # loading a preset from the command line hides the window
        # Effects create their backends in another thread
        time.sleep(0.7)
        self.check_alive()

    def missing_plugin(self):
        # DeepFilterNet has a second model that is optional
        return bool(re.search(r"(?<!libdpdfnet_ladspa) is not installed|Could not find the plugin", self.log()))

    def stop(self):
        """Quit, and check that it was clean."""
        self.check_alive()
        self.command("-q")
        try:
            code = self.app.wait(15)
        except subprocess.TimeoutExpired:
            raise Failure("Easy Effects did not quit") from None
        check(code == 0, f"Easy Effects returned {code} when quitting: {self.log_tail()}")
        self.check_log()

    def opened(self):
        """The addresses that were sent to the web browser. It is ours, and only writes them down."""
        path = self.root / "opened"
        return path.read_text() if path.exists() else ""

    def check_log(self):
        # The KDE libraries complain about themselves when a page closes
        log = re.sub(r"(?m)^qrc:/qt/qml/org/kde/.*$", "", self.log())
        found = FORBIDDEN.search(log)
        check(not found, f"error in the log: {found and log[found.start():found.end() + 200]}")
        reports = list(self.artifacts.glob("asan*"))
        check(not reports, f"memory error, see {[str(r) for r in reports]}")

    def set_property(self, effect, name, value, kind="output"):
        """Change a control of an effect like other applications do, for example set_property("gate#0", ...)"""
        self.ask(f"set_property:{kind}:{effect.replace('#', ':')}:{name}:{value}\n", reply=False)

    def get_property(self, effect, name, kind="output"):
        return self.ask(f"get_property:{kind}:{effect.replace('#', ':')}:{name}\n")

    def ask(self, message, reply=True, timeout=5):
        """Send a message to the local server and return the answer."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(timeout)
            c.connect(str(self.root / "run/EasyEffectsServer"))
            c.sendall(message.encode() if isinstance(message, str) else message)
            if not reply:
                time.sleep(0.2)  # the message is lost if we leave before it is read
                return None
            try:
                return c.recv(4096).decode().strip()
            except TimeoutError:
                raise Failure(f"the local server did not answer {message!r}") from None

    def busy(self):
        """Measure the threads of Easy Effects inside a with block, see Busy."""
        return Busy(self.app_pid())

    def send(self, text):
        """Send several messages at once, and wait until all of them have been read."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as c:
            c.settimeout(20)
            try:
                c.connect(str(self.root / "run/EasyEffectsServer"))
                c.sendall((text + "get_global_bypass\n").encode())
                c.recv(100)
            except TimeoutError:
                raise Failure(f"no answer in 20 s after {text[:100]!r}") from None
            except ConnectionError:
                time.sleep(0.2)
                self.check_alive()  # it explains why there is nobody there
                raise

    def dump(self, name):
        """Keep the state of PipeWire next to the logs."""
        (self.artifacts / f"{name}.json").write_text(self.run("pw-dump").stdout)

    # Streams

    def start_pulse(self):
        """Start the server for the applications that use PulseAudio, as web browsers do."""
        self.env["PULSE_SERVER"] = f"unix:{self.root}/run/pulse/native"
        self.pulse = self.spawn(["pipewire-pulse"], "pipewire-pulse")
        wait_for("the PulseAudio socket", (self.root / "run/pulse/native").exists)

    def browser(self, name="browser", device=None):
        """A player that can be paused, see pulse_player.py."""
        return Browser(self, name, device)

    def play(self, samples, target=SINK, name="test_player", rate=audio.RATE, wait=False, options=()):
        path = self.root / f"{name}-{time.monotonic_ns()}.wav"
        audio.write(path, samples, rate)
        p = self.spawn(["pw-play", "--target", target, "-P", "{ node.name=%s }" % name, *options, str(path)], name)
        if wait:
            p.wait(len(samples) / rate + 15)
        return p

    def record(self, target, name="test_recorder", monitor=True):
        return Recording(self, target, name, monitor)

    def capture(self, samples, target="speakers", rate=audio.RATE, during=None, options=()):
        """Play samples through Easy Effects and return what reaches the device."""
        with self.record(target) as r:
            player = self.play(samples, rate=rate, options=options)
            if during is not None:
                during()
            player.wait(len(samples) / rate + 20)
            time.sleep(0.4)
        self.check_alive()
        return r.samples


class SoundCard:
    """A card with jacks, that is needed to know what happens when headphones are plugged."""

    def __init__(self, session, name="card"):
        program = session.root / "sound_card"
        if shutil.which("cc") is None or shutil.which("pkg-config") is None:
            raise Skip("there is no C compiler")
        flags = session.run("pkg-config", "--cflags", "--libs", "libpipewire-0.3", check=False)
        if flags.returncode:
            raise Skip("the development files of PipeWire are not installed")
        session.run("cc", "-o", str(program), str(Path(__file__).parent / "sound_card.c"), *flags.stdout.split(),
                    timeout=60)
        with open(session.artifacts / f"{name}.log", "ab") as f:
            self.process = subprocess.Popen([str(program), name], env=session.env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=f, text=True)
        session.processes.append(self.process)
        answer = self.process.stdout.readline().strip()
        check(answer.isdigit(), "the sound card could not be created")
        self.id = int(answer)

    def route(self, name, description, direction="out", device=0, available=True):
        """What is in use now, for example the speakers or the headphones."""
        self.process.stdin.write(f"{device} {direction} {device} {name} {'yes' if available else 'no'} {description}\n")
        self.process.stdin.flush()
        check(self.process.stdout.readline().strip() == "ok", "the sound card did not change its route")

    def unplug(self):
        self.process.stdin.close()
        self.process.wait(5)


class Browser:
    def __init__(self, session, name, device):
        command = [sys.executable, str(Path(__file__).parent / "pulse_player.py"), name, *([device] if device else [])]
        with open(session.artifacts / f"{name}.log", "ab") as f:
            self.process = subprocess.Popen(command, env=session.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=f, text=True)
        session.processes.append(self.process)
        check(self.process.stdout.readline().strip() == "ready", f"{name} could not play")

    def _order(self, text):
        self.process.stdin.write(text + "\n")
        self.process.stdin.flush()

    def pause(self):
        self._order("pause")

    def play(self):
        self._order("play")

    def clock(self, seconds):
        """Pairs of real time and position of the stream, in seconds."""
        self._order(f"clock {seconds}")
        pairs = []
        while (line := self.process.stdout.readline().strip()) not in ("end", ""):
            pairs.append(tuple(map(float, line.split())))
        return pairs

    def quit(self):
        self._order("quit")
        self.process.wait(5)


class Busy:
    """Finds how long the audio thread works without a pause.

    Linux kills a program when one of its real-time threads uses the processor for more than a limit without waiting
    for anything. The limit that rtkit sets for PipeWire applications is 200 ms. The tests do not run with real-time
    priority, so they are not killed, but the kernel gives the same numbers: the time used by a thread, and how many
    times it waited.
    """

    def __init__(self, pid):
        self.pid = pid
        self.longest = 0.0  # ms, of the audio threads
        self.used = 0.0  # ms
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _read(self, task):
        used = int((task / "schedstat").read_text().split()[0]) / 1e6
        waits = int(re.search(r"^voluntary_ctxt_switches:\s+(\d+)", (task / "status").read_text(), re.M)[1])
        return used, waits

    def _sample(self):
        state = {}
        while not self._stop.wait(0.004):
            for task in Path(f"/proc/{self.pid}/task").glob("*"):
                try:
                    if task.name not in state:
                        audio_thread = (task / "comm").read_text().startswith("data-loop")
                        state[task.name] = [audio_thread, *self._read(task), 0.0]
                    known = state[task.name]
                    if not known[0]:
                        continue
                    used, waits = self._read(task)
                except (OSError, IndexError, TypeError):  # the thread has ended
                    continue
                self.used += used - known[1]
                if waits != known[2]:
                    known[3] = 0.0
                else:
                    known[3] += used - known[1]
                    self.longest = max(self.longest, known[3])
                known[1:3] = used, waits

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()


class Recording:
    def __init__(self, session, target, name, monitor):
        self.session, self.target, self.name, self.monitor = session, target, name, monitor
        self.path = session.artifacts / f"{name}-{time.monotonic_ns()}.wav"

    def __enter__(self):
        props = "{ node.name=%s %s }" % (self.name, "stream.capture.sink=true" if self.monitor else "")
        self.process = self.session.spawn(
            ["pw-record", "--target", self.target, "-P", props, "--format", "f32", "--rate", str(audio.RATE),
             "--channels", "2", str(self.path)], self.name)
        wait_for("the recorder", lambda: self.session.graph().sources_of(self.name))
        return self

    def __exit__(self, *_):
        self.process.send_signal(signal.SIGINT)
        self.process.wait(5)
        self.samples = audio.read(self.path)


class Graph:
    """What pw-dump tells about nodes, ports and links."""

    def __init__(self, objects):
        self.nodes, self._ports, links, names = {}, {}, [], {}
        port_names, port_links = {}, []
        for o in objects:
            info = o.get("info") or {}
            if o["type"] == "PipeWire:Interface:Node":
                name = (info.get("props") or {}).get("node.name", "")
                names[o["id"]] = name
                self.nodes[name] = {"id": o["id"], "state": info.get("state"), "props": info.get("props") or {}}
            elif o["type"] == "PipeWire:Interface:Port":
                props = info.get("props") or {}
                self._ports.setdefault(props.get("node.id"), []).append(o["id"])
                port_names[o["id"]] = props.get("port.name", "")
            elif o["type"] == "PipeWire:Interface:Link":
                links.append((info.get("output-node-id"), info.get("input-node-id")))
                port_links.append((info.get("output-port-id"), info.get("input-port-id")))
        self.links = {(names.get(a, "?"), names.get(b, "?")) for a, b in links}
        # (origin node, origin port, destination node, destination port)
        self.port_links = sorted((names.get(a, "?"), port_names.get(c, "?"), names.get(b, "?"), port_names.get(d, "?"))
                                 for (a, b), (c, d) in zip(links, port_links))

    def node(self, name):
        check(name in self.nodes, f"there is no node {name}")
        return self.nodes[name]

    def ports(self, name):
        return self._ports.get(self.nodes[name]["id"], []) if name in self.nodes else []

    def ours(self):
        return sorted(n for n in self.nodes if n.startswith(("ee_", "easyeffects")))

    def sources_of(self, name):
        return sorted(a for a, b in self.links if b == name)

    def targets_of(self, name):
        return sorted(b for a, b in self.links if a == name)

    def reaches(self, origin, destination):
        seen, queue = set(), [origin]
        while queue:
            n = queue.pop()
            if n == destination:
                return True
            if n not in seen:
                seen.add(n)
                queue += self.targets_of(n)
        return False
