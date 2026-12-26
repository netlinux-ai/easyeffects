#!/usr/bin/env python3
"""Run the Easy Effects tests that need a whole machine. See ../README.md."""

import argparse
import fnmatch
import json
import shutil
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np  # noqa: E402

from machine import Machine, audio, check, install_deb, install_source, prepare, wait_for  # noqa: E402
from session import Failure  # noqa: E402

SINK = "easyeffects_sink"
FLAT = {"band0": {"type": "Bell", "mode": "APO (DR)", "slope": "x1", "solo": False, "mute": False, "frequency": 1000.0,
                  "gain": 0.0, "q": 1.5, "width": 4.0}}
QUIETER = [("equalizer#0", {"bypass": False, "input-gain": 0.0, "output-gain": -12.0, "mode": "IIR", "num-bands": 1,
                            "split-channels": False, "left": FLAT, "right": FLAT})]
TESTS = {}


def test(function):
    TESTS[function.__name__] = function
    return function


def begin(m, mode, **more):
    """The user has one preset, and follows the default device."""
    # A system wide setup may hide the volume of the emulated card
    m.ssh("amixer -q -c 0 sset Master 100% unmute; amixer -q -c 0 sset PCM 100% unmute; true", ok=False)
    # Some kernels do not restore a lower volume after sleeping, also without Easy Effects
    m.ssh("wpctl set-volume @DEFAULT_SINK@ 1.0", ok=False)
    m.preset("quieter", QUIETER)
    m.settings(EffectsPipelines={"enableInputPipeline": False, "singleNodePipeline": mode == "single", **more})
    m.start_app()


def level(m, card, frequency=440, seconds=1.5):
    """Level of the test tone in what the card plays now, in dB."""
    before = len(m.heard(card))
    time.sleep(seconds + 0.5)
    new = m.heard(card)[before:]
    n = audio.RATE // 10
    # The median ignores the blocks that a busy host loses
    return float(np.median([audio.level_at(new[i:i + n, 0], frequency) for i in range(0, len(new) - n, n)] or [-240.0]))


def hears(m, card, what, timeout=25):
    return wait_for(what, lambda: (lambda v: v if v > -50 else None)(level(m, card)), timeout)


def output(m):
    """The devices that get our sound."""
    g = m.graph()
    return [n for n in g.nodes if n.startswith("alsa_output") and g.reaches(SINK, n)]


@test
def playback(m, mode, note):
    """The sound of a player goes through the effects and a real driver."""
    begin(m, mode)
    m.play()
    plain = hears(m, "built_in", "sound in the built-in card")
    m.ssh("easyeffects -l quieter")
    time.sleep(2)
    change = level(m, "built_in") - plain
    note(f"-12 dB gave {change:.1f} dB")
    check(abs(change + 12) < 0.5, f"the preset should change the level by -12 dB, not {change:.1f}")


@test
def usb_card_unplugged(m, mode, note):
    """The USB card in use is unplugged while playing, and plugged again."""
    begin(m, mode)
    m.plug_usb()
    name = wait_for("the USB card", lambda: next((n for n in m.graph().nodes if n.startswith("alsa_output.usb")), None),
                    30)
    m.ssh(f"wpctl set-default {m.graph().node(name)['id']}")
    m.play(120)
    hears(m, "usb", "sound in the USB card")
    for n in range(3):
        m.unplug_usb()
        hears(m, "built_in", f"sound in the built-in card after unplugging ({n + 1})")
        m.app_alive()
        m.plug_usb()
        hears(m, "usb", f"sound in the USB card after plugging it again ({n + 1})")
    check(m.graph().targets_of("test_player") == [SINK], "the player is not connected to Easy Effects")
    note("3 times")


@test
def suspend_while_playing(m, mode, note):
    """The machine sleeps and wakes up during playback."""
    begin(m, mode)
    m.play(180)
    before = hears(m, "built_in", "sound")
    m.suspend()
    m.app_alive()
    after = hears(m, "built_in", "sound after waking up")
    note(f"{before:.1f} dB before, {after:.1f} dB after")
    check(abs(after - before) < 1, f"the level changed from {before:.1f} to {after:.1f} dB")


@test
def suspend_while_idle(m, mode, note):
    """The machine sleeps with nothing playing. Sound works afterwards."""
    begin(m, mode, outputInactivityTimeout=1)
    time.sleep(8)
    m.suspend()
    m.app_alive()
    m.play()
    hears(m, "built_in", "sound after waking up")


@test
def sound_server_restart(m, mode, note):
    """PipeWire is restarted by its service, as an update does."""
    begin(m, mode)
    m.play()
    hears(m, "built_in", "sound")
    m.ssh("systemctl --user restart pipewire wireplumber pipewire-pulse")
    time.sleep(4)
    state = m.app_state()
    note(f"Easy Effects is {state.get('ActiveState')} ({state.get('Result')})")
    check(state.get("Result") in ("success", "exit-code"), f"it crashed: {state}")
    if state.get("ActiveState") == "active":
        m.ssh("systemctl --user stop ee")
    m.start_app()
    m.play()
    hears(m, "built_in", "sound after starting it again")


@test
def start_with_the_session(m, mode, note):
    """It starts together with the sound server at boot, and settings are kept."""
    begin(m, mode)
    m.ssh("easyeffects -l quieter; sleep 1; easyeffects -q; sleep 1")
    m.ssh("mkdir -p ~/.config/systemd/user; printf '[Service]\\nExecStart=/usr/bin/easyeffects --debug --service-mode\\n"
          "Environment=QT_QPA_PLATFORM=offscreen\\n[Install]\\nWantedBy=default.target\\n' > "
          "~/.config/systemd/user/ee.service; systemctl --user stop ee; systemctl --user daemon-reload; "
          "systemctl --user enable ee")
    boot = m.ssh("cat /proc/sys/kernel/random/boot_id").stdout
    m.ssh("sudo reboot", ok=False)
    wait_for("the reboot", lambda: m.ssh("cat /proc/sys/kernel/random/boot_id", ok=False).stdout not in ("", boot), 120, 1)
    wait_for("Easy Effects", m.app_ready, 40, 0.5)
    # The answer is empty when the application takes more than 0.5 s to reply
    wait_for("the preset", lambda: "quieter" in m.ssh("easyeffects -a output").stdout, 10, 1)
    m.play()
    quiet = hears(m, "built_in", "sound after booting")
    m.ssh("easyeffects --bypass 1")
    time.sleep(2)
    change = quiet - level(m, "built_in")
    note(f"the preset gives {change:.1f} dB")
    check(abs(change + 12) < 0.5, f"the preset is not applied after booting: {change:.1f} dB")


@test
def no_sound_card(m, mode, note):
    """There is no output device at start. One appears later."""
    m.ssh("echo snd_hda_intel | sudo tee /sys/module/snd_hda_intel/drivers/pci:snd_hda_intel/module/name >/dev/null; "
          "for d in /sys/bus/pci/drivers/snd_hda_intel/0000:*; do basename $d | sudo tee "
          "/sys/bus/pci/drivers/snd_hda_intel/unbind; done", ok=False)
    wait_for("the card to be removed", lambda: not [n for n in m.graph().nodes if n.startswith("alsa_output")], 20)
    begin(m, mode)
    time.sleep(2)
    m.app_alive()
    m.plug_usb()
    m.play()
    hears(m, "usb", "sound in the first card that appears")


def execute(name, mode, image, folder, key, keep):
    folder = folder / f"{name}.{mode}"
    shutil.rmtree(folder, ignore_errors=True)
    notes, start, detail = [], time.monotonic(), ""
    try:
        with Machine(image, folder, key) as m:
            try:
                wait_for("the sound server", lambda: m.ssh("pw-dump >/dev/null", ok=False).returncode == 0, 60, 0.5)
                TESTS[name](m, mode, notes.append)
                m.app_alive()
                check("parsing error" not in m.app_log(), "a preset is not valid")
                check("AddressSanitizer" not in m.app_log(), "memory error")
            finally:
                (folder / "easyeffects.log").write_text(m.app_log(3000))
                (folder / "journal.log").write_text(m.ssh("journalctl -b -o short-precise --no-pager", ok=False).stdout)
                (folder / "graph.json").write_text(m.ssh("pw-dump", ok=False).stdout)
        status = "pass"
    except Failure as e:
        status, detail = "fail", str(e)
    except Exception:
        status, detail = "error", traceback.format_exc()
    if status == "pass" and not keep:
        shutil.rmtree(folder, ignore_errors=True)
    return {"test": name, "mode": mode, "status": status, "seconds": round(time.monotonic() - start, 1),
            "detail": detail, "notes": notes}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", default="vm-tests", help="disk images and results (default: %(default)s)")
    sub = p.add_subparsers(dest="action", required=True)
    b = sub.add_parser("prepare", help="make the disk image")
    b.add_argument("--cloud-image", required=True, help="from Ubuntu, or from Arch Linux with --source")
    what = b.add_mutually_exclusive_group(required=True)
    what.add_argument("--deb", help="the Easy Effects package to test")
    what.add_argument("--source", help="folder with the git repository. Its last commit is built in Arch Linux")
    sub.add_parser("integration", help="run the integration tests inside the machine made with --source. "
                   "The other arguments are for integration/run.py")
    r = sub.add_parser("test", help="run the tests")
    r.add_argument("patterns", nargs="*")
    r.add_argument("--mode", choices=("nodes", "single", "both"), default="both")
    r.add_argument("-j", "--jobs", type=int, default=2, help="machines at once, 2 GB of memory each")
    r.add_argument("--keep", action="store_true")
    a, others = p.parse_known_args()
    if others and a.action != "integration":
        p.error(f"unknown arguments: {' '.join(others)}")

    folder = Path(a.folder).resolve()
    image, key = folder / "easyeffects.qcow2", folder / "key"
    if a.action == "prepare":
        folder.mkdir(parents=True, exist_ok=True)
        start = time.monotonic()
        install = (lambda m: install_deb(m, a.deb)) if a.deb else (lambda m: install_source(m, a.source))
        prepare(a.cloud_image, install, image, folder / "prepare", key)
        print(f"{image} is ready after {time.monotonic() - start:.0f} s")
        return 0

    if not image.exists():
        sys.exit("run the prepare action first")
    if a.action == "integration":
        with Machine(image, folder / "integration", key, processors=6, memory=6144) as m:
            # The tests of this folder, that may be newer than the ones in the image
            tests = Path(__file__).parent.parent / "integration"
            m.ssh("mkdir -p tests")
            for f in tests.glob("*.py"):
                m.copy(f, f"tests/{f.name}")
            r = m.ssh("python3 tests/run.py --binary /usr/bin/easyeffects --workdir ~/w --artifacts ~/r "
                      + " ".join(f"'{x}'" for x in others) + " 2>&1", ok=False, timeout=3000)
            m.ssh("tar -czf r.tar.gz r", ok=False)
            m.fetch("r.tar.gz", folder / "integration/results.tar.gz")
        print(r.stdout)
        return r.returncode

    modes = ("nodes", "single") if a.mode == "both" else (a.mode,)
    selected = [(n, m) for n in TESTS for m in modes
                if not a.patterns or any(fnmatch.fnmatch(n, x) for x in a.patterns)]
    results = []
    with ThreadPoolExecutor(a.jobs) as pool:
        for f in as_completed([pool.submit(execute, n, m, image, folder / "results", key, a.keep) for n, m in selected]):
            r = f.result()
            results.append(r)
            print(f"{r['status'].upper():6}{r['test']:26}{r['mode']:8}{r['seconds']:6.1f} s  {'; '.join(r['notes'])}",
                  flush=True)
            if r["detail"]:
                print("      " + r["detail"].strip().replace("\n", "\n      "), flush=True)
    (folder / "results").mkdir(exist_ok=True)
    (folder / "results/results.json").write_text(json.dumps(results, indent=1))
    failed = sum(r["status"] != "pass" for r in results)
    print(f"\n{len(results) - failed} of {len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
