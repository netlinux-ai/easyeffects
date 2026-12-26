"""A virtual machine with emulated sound cards, controlled through SSH and QMP."""

import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "integration"))

import numpy as np  # noqa: E402

import audio  # noqa: E402
from session import Failure, Graph, check, wait_for  # noqa: E402

USER = "tester"

CLOUD_CONFIG = """#cloud-config
hostname: easyeffects-test
users:
  - name: {user}
    shell: /bin/bash
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    groups: [audio]
    ssh_authorized_keys: ["{key}"]
"""

# The kernel of cloud images has no sound drivers
PACKAGES = ("linux-image-generic pipewire pipewire-pulse pipewire-alsa wireplumber alsa-utils dbus-user-session jq "
            "lsp-plugins-lv2 calf-plugins")

# What the package of Arch Linux needs to be built and to run, the effect plugins, and what the integration tests use
ARCH_PACKAGES = (
    "base-devel cmake extra-cmake-modules ninja intltool appstream ladspa kirigami kirigami-addons kiconthemes "
    "kconfigwidgets qqc2-desktop-style breeze-icons qt6-base qt6-graphs pipewire pipewire-pulse pipewire-alsa "
    "wireplumber lilv libsamplerate libsndfile zita-convolver libebur128 rnnoise soundtouch libbs2b nlohmann-json tbb "
    "speexdsp gsl webrtc-audio-processing calf deepfilternet-ladspa lsp-plugins-lv2 mda.lv2 x42-plugins-lv2 "
    "zam-plugins-lv2 alsa-utils jq python-numpy python-gobject at-spi2-core xorg-server-xvfb xdotool")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Machine:
    """Runs from a temporary layer over the disk image. So every machine starts
    from the same state. With persistent=True the changes are kept."""

    def __init__(self, image, folder, key, persistent=False, seed=None, processors=2, memory=2048):
        self.folder, self.key = Path(folder), Path(key)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.disk = Path(image)
        if not persistent:
            self.disk = self.folder / "disk.qcow2"
            subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", str(Path(image).resolve()),
                            str(self.disk)], check=True)
        self.seed, self.persistent = seed, persistent
        self.processors, self.memory = processors, memory
        self.port = free_port()
        self.process = self.qmp_socket = None

    # Life cycle

    def __enter__(self):
        # Every card writes what it plays to a file in the host
        command = [
            "qemu-system-x86_64", "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", str(self.processors), "-m", str(self.memory),
            "-display", "none", "-serial", f"file:{self.folder}/console.log",
            "-global", "ICH9-LPC.disable_s3=0",
            "-drive", f"file={self.disk},if=virtio",
            "-nic", f"user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:{self.port}-:22",
            "-qmp", f"unix:{self.folder}/qmp,server=on,wait=off",
            "-audiodev", f"wav,id=built_in,path={self.folder}/built_in.wav,out.frequency=48000",
            "-device", "intel-hda", "-device", "hda-duplex,audiodev=built_in",
            "-audiodev", f"wav,id=usb,path={self.folder}/usb.wav,out.frequency=48000",
            "-device", "qemu-xhci,id=xhci",
        ]
        if self.seed:
            command += ["-drive", f"file={self.seed},if=virtio,format=raw"]
        self.process = subprocess.Popen(command, stdout=open(self.folder / "qemu.log", "w"), stderr=subprocess.STDOUT)
        try:
            self.connect()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(20)
        if not self.persistent:
            self.disk.unlink(missing_ok=True)

    def shutdown(self):
        self.ssh("sudo poweroff", ok=False)
        self.process.wait(90)

    def connect(self, timeout=180):
        def ready():
            check(self.process.poll() is None, "QEMU ended: " + (self.folder / "qemu.log").read_text()[-400:])
            return self.ssh("true", ok=False, timeout=15).returncode == 0
        wait_for("the virtual machine", ready, timeout, 1)

    # Control from outside

    def qmp(self, command, **arguments):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(20)
            s.connect(f"{self.folder}/qmp")
            f = s.makefile("rw")
            f.readline()
            for c in ({"execute": "qmp_capabilities"}, {"execute": command, "arguments": arguments}):
                f.write(json.dumps(c) + "\n")
                f.flush()
                while True:
                    reply = json.loads(f.readline())
                    if "error" in reply:
                        raise Failure(f"{command}: {reply['error']['desc']}")
                    if "return" in reply:
                        break
        return reply["return"]

    def plug_usb(self):
        self.qmp("device_add", driver="usb-audio", id="usbcard", audiodev="usb", bus="xhci.0")

    def unplug_usb(self):
        self.qmp("device_del", id="usbcard")

    def suspend(self, seconds=5):
        # Only once for each machine. QEMU wakes up at once from the following ones.
        self.ssh("sudo systemctl suspend", ok=False, timeout=8)
        wait_for("the machine to sleep", lambda: self.qmp("query-status")["status"] == "suspended", 40, 0.5)
        time.sleep(seconds)
        self.qmp("system_wakeup")
        self.connect(60)

    def heard(self, card):
        """Everything that a card has played until now."""
        path = self.folder / f"{card}.wav"
        raw = path.read_bytes() if path.exists() else b""
        if len(raw) < 1000:
            return np.zeros((0, 2))
        return np.frombuffer(raw[44:44 + (len(raw) - 44) // 4 * 4], "<i2").reshape(-1, 2) / 32768.0

    # Control from inside

    def ssh(self, command, ok=True, timeout=60):
        environment = "export XDG_RUNTIME_DIR=/run/user/$(id -u); export QT_QPA_PLATFORM=offscreen; "
        try:
            r = subprocess.run(["ssh", "-q", "-i", str(self.key), "-p", str(self.port), "-o", "StrictHostKeyChecking=no",
                                "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes",
                                f"{USER}@127.0.0.1", environment + command],
                               capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            if ok:
                raise Failure(f"timeout: {command}") from None
            return subprocess.CompletedProcess(e.cmd, 255, "", "timeout")
        if ok and r.returncode:
            raise Failure(f"{command} returned {r.returncode}: {(r.stderr or r.stdout).strip()[-500:]}")
        return r

    def copy(self, source, destination):
        subprocess.run(["scp", "-q", "-i", str(self.key), "-P", str(self.port), "-o", "StrictHostKeyChecking=no", "-o",
                        "UserKnownHostsFile=/dev/null", str(source), f"{USER}@127.0.0.1:{destination}"], check=True)

    def fetch(self, source, destination):
        subprocess.run(["scp", "-q", "-i", str(self.key), "-P", str(self.port), "-o", "StrictHostKeyChecking=no", "-o",
                        "UserKnownHostsFile=/dev/null", f"{USER}@127.0.0.1:{source}", str(destination)], check=True)

    def graph(self):
        for _ in range(5):
            r = self.ssh("pw-dump", ok=False)
            try:
                return Graph(json.loads(r.stdout))
            except json.JSONDecodeError:
                time.sleep(0.3)
        raise Failure(f"pw-dump does not work: {r.stderr[-300:]}")

    # Easy Effects, as a service of the user

    def settings(self, **groups):
        text = "".join(f"[{g}]\n" + "".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}\n"
                                           for k, v in values.items()) + "\n" for g, values in groups.items())
        local = self.folder / "easyeffectsrc"
        local.write_text(text)
        self.ssh("mkdir -p ~/.config/easyeffects/db ~/.local/share/easyeffects/output")
        self.copy(local, ".config/easyeffects/db/easyeffectsrc")

    def preset(self, name, effects):
        section = {"blocklist": [], "plugins_order": [e[0] for e in effects], **dict(effects)}
        local = self.folder / f"{name}.json"
        local.write_text(json.dumps({"output": section}))
        self.ssh("mkdir -p ~/.local/share/easyeffects/output")
        self.copy(local, f".local/share/easyeffects/output/{name}.json")

    def start_app(self):
        self.ssh("systemctl --user reset-failed ee 2>/dev/null; systemd-run --user --unit=ee "
                 "-E QT_QPA_PLATFORM=offscreen easyeffects --debug --service-mode")
        wait_for("Easy Effects", self.app_ready, 40, 0.5)

    def app_ready(self):
        self.app_alive()
        return "easyeffects_sink" in self.graph().nodes

    def app_state(self):
        r = self.ssh("systemctl --user show ee -p ActiveState -p Result -p ExecMainStatus", ok=False)
        return dict(x.split("=", 1) for x in r.stdout.split())

    def app_alive(self):
        state = self.app_state()
        check(state.get("ActiveState") == "active", f"Easy Effects is not running: {state} {self.app_log(6)}")

    def app_log(self, lines=400):
        return self.ssh(f"journalctl --user -u ee -n {lines} -o cat --no-pager", ok=False).stdout

    def play(self, seconds=60, frequency=440):
        local = self.folder / f"tone{frequency}.wav"
        audio.write(local, audio.stereo(audio.tone(frequency, seconds)))
        self.copy(local, "tone.wav")
        self.ssh("systemctl --user stop player 2>/dev/null; systemctl --user reset-failed player 2>/dev/null; "
                 "systemd-run --user --unit=player pw-play -P '{ node.name=test_player }' tone.wav", ok=True)

    def stop_player(self):
        self.ssh("systemctl --user stop player", ok=False)


def install_deb(m, deb):
    """Ubuntu, with the package that users get."""
    apt = "sudo DEBIAN_FRONTEND=noninteractive apt-get -qq -o DPkg::Lock::Timeout=300 "
    m.ssh(apt + "update", timeout=300)
    m.ssh(apt + "install -y --no-install-recommends " + PACKAGES, timeout=1500)
    m.copy(deb, "easyeffects.deb")
    m.ssh(apt + "install -y --no-install-recommends ./easyeffects.deb", timeout=1500)
    m.ssh("sudo apt-get purge -y -qq 'linux-image-*virtual*' || true; "
          "sudo systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer || true; "
          "sudo apt-get clean", ok=False, timeout=300)


def install_source(m, source):
    """Arch Linux, that has the newest versions of everything, with the last commit of this folder."""
    archive = m.folder / "source.tar"
    subprocess.run(["git", "-C", str(source), "archive", "-o", str(archive.resolve()), "HEAD"], check=True)
    m.copy(archive, "source.tar")
    m.ssh("sudo pacman-key --init && sudo pacman-key --populate archlinux", timeout=300)
    m.ssh("sudo pacman -Syu --noconfirm --needed --quiet " + ARCH_PACKAGES, timeout=1800)
    m.ssh("mkdir -p source && tar -xf source.tar -C source && cmake -S source -B build -G Ninja "
          "-DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr", timeout=300)
    m.ssh("cmake --build build --parallel 4 2>&1 | tail -n 40; exit ${PIPESTATUS[0]}", timeout=3000)
    m.ssh("sudo cmake --install build && rm -rf build source.tar && sudo pacman -Scc --noconfirm", timeout=300)
    print(m.ssh("pacman -Q pipewire wireplumber qt6-base kirigami linux").stdout.strip())


def prepare(cloud_image, install, output, folder, key):
    """Make the disk image that the tests use. install is called with the machine running."""
    folder, output = Path(folder), Path(output)
    folder.mkdir(parents=True, exist_ok=True)
    if not key.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    (folder / "user-data").write_text(CLOUD_CONFIG.format(user=USER, key=key.with_suffix(".pub").read_text().strip()))
    (folder / "meta-data").write_text("instance-id: easyeffects-test\n")
    subprocess.run(["cloud-localds", str(folder / "seed.img"), str(folder / "user-data"), str(folder / "meta-data")],
                   check=True)
    partial = output.with_suffix(".partial")
    shutil.copy(cloud_image, partial)
    subprocess.run(["qemu-img", "resize", "-q", str(partial), "16G"], check=True)

    with Machine(partial, folder, key, persistent=True, seed=folder / "seed.img", processors=6, memory=6144) as m:
        m.ssh("sudo cloud-init status --wait", ok=False, timeout=300)
        install(m)
        # The session of the user starts with the machine, as it does with automatic login
        m.ssh(f"sudo loginctl enable-linger {USER}")
        m.ssh("sync")
        m.shutdown()
    partial.rename(output)
