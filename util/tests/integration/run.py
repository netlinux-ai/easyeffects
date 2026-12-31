#!/usr/bin/env python3
"""Run the Easy Effects integration tests. See TESTING.md."""

import argparse
import fnmatch
import json
import multiprocessing
import os
import re
import shutil
import signal
import sys
import tempfile
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from xml.sax.saxutils import quoteattr

sys.path.insert(0, str(Path(__file__).parent))

TOOLS = ("pipewire", "wireplumber", "dbus-daemon", "pw-cli", "pw-dump", "pw-metadata", "pw-play", "pw-record")


class Context:
    """What a test receives."""

    def __init__(self, binary, workdir, artifacts, mode, gui, seed, minutes):
        self.binary, self.workdir, self.artifacts = binary, workdir, Path(artifacts)
        self.mode, self.gui, self.seed, self.minutes = mode, gui, seed, minutes
        self.notes = []
        self.answered = {}  # what answered in the interface, and the settings that changed with it
        self.proofs = []

    def session(self, mode=None, **options):
        from session import Session
        mode = mode or self.mode
        folder = self.artifacts / mode if mode != self.mode else self.artifacts
        return Session(self.binary, self.workdir, folder, mode, self.gui, **options)

    def operated(self, handlers, changed):
        """The mouse did something, these handlers answered, and these settings changed."""
        for h in handlers:
            self.answered.setdefault(h, set()).update(changed)

    def proves(self, *what):
        """This test checks the result of these actions, "File: label" or a feature. It counts only if the test passes."""
        self.proofs += what

    def note(self, text):
        """Text shown in the report next to the result."""
        self.notes.append(text)


def execute(name, function, mode, options):
    """Run a test. The report always tells when it needed more than one attempt."""
    first = attempt(name, function, mode, options)
    result = first
    for n in range(options["retries"]):
        if result["status"] not in ("fail", "error"):
            break
        result = attempt(name, function, mode, options)
        result["notes"].insert(0, f"ATTEMPT {n + 2}, the first one failed: {first['detail'].splitlines()[0]}")
    return result


def interrupted(number, frame):
    raise SystemExit(f"stopped by the signal {number}")  # the session of the test cleans up on its way out


def attempt(name, function, mode, options):
    import actions  # noqa: F401
    import operate  # noqa: F401
    import reports  # noqa: F401
    import scenarios
    from session import Failure, Skip

    signal.signal(signal.SIGTERM, interrupted)
    artifacts = Path(options["artifacts"]) / f"{name}.{mode}"
    shutil.rmtree(artifacts, ignore_errors=True)
    context = Context(options["binary"], options["workdir"], artifacts, mode, scenarios.TESTS[function].gui,
                      options["seed"], options["minutes"])
    start, detail = time.monotonic(), ""
    try:
        scenarios.TESTS[function].run(context, name)
        status = "pass"
    except Skip as e:
        status, detail = "skip", str(e)
    except Failure as e:
        status, detail = "fail", str(e)
    except Exception:
        status, detail = "error", traceback.format_exc()
    if status in ("fail", "error"):
        # What the memory checker found explains more than the check that failed
        for report in sorted(artifacts.rglob("asan*")):
            text = report.read_text(errors="replace").splitlines()
            detail += "\n" + "\n".join([x for x in text if "ERROR: " in x or "/src/" in x][:6])
    for log in artifacts.rglob("easyeffects.log"):
        context.operated(re.findall(r"INTERFACE-HANDLER (\S+:\d+)", log.read_text(errors="replace")), ())
    if status == "pass" and not options["keep"]:
        shutil.rmtree(artifacts, ignore_errors=True)
    return {"test": name, "mode": mode, "status": status, "seconds": round(time.monotonic() - start, 1),
            "detail": detail, "notes": context.notes,
            "interface": {k: sorted(v) for k, v in context.answered.items()}, "proves": context.proofs}


def junit(results, path):
    def case(r):
        head = f'<testcase classname={quoteattr(r["mode"])} name={quoteattr(r["test"])} time="{r["seconds"]}"'
        if r["status"] == "pass":
            return head + "/>"
        tag = {"fail": "failure", "error": "error", "skip": "skipped"}[r["status"]]
        return f'{head}><{tag} message={quoteattr(r["detail"][-1000:])}/></testcase>'

    count = lambda s: sum(r["status"] == s for r in results)
    path.write_text(
        f'<?xml version="1.0"?>\n<testsuite name="easyeffects" tests="{len(results)}" failures="{count("fail")}" '
        f'errors="{count("error")}" skipped="{count("skip")}">\n' + "\n".join(map(case, results)) + "\n</testsuite>\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("patterns", nargs="*", help="only run the tests that match, for example 'effect.*'")
    p.add_argument("--binary", default="build/src/easyeffects", help="default: %(default)s")
    p.add_argument("--mode", choices=("nodes", "single", "both"), default="both",
                   help="one PipeWire node per effect, everything in a single node, or both (default)")
    p.add_argument("-j", "--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    p.add_argument("--artifacts", default="test-results", help="logs and recordings (default: %(default)s)")
    p.add_argument("--workdir", default=tempfile.gettempdir(), help="for temporary files; must be a short path")
    p.add_argument("--seed", type=int, default=1, help="for the tests with random actions")
    p.add_argument("--minutes", type=float, default=0.5, help="duration of the memory test (default: %(default)s)")
    p.add_argument("--retries", type=int, default=0,
                   help="repeat a failed test. For slow builds, where the machine can lose audio blocks")
    p.add_argument("--keep", action="store_true", help="also keep the artifacts of the tests that pass")
    p.add_argument("--exclude", nargs="+", default=[], metavar="PATTERN", help="do not run the tests that match")
    p.add_argument("--list", action="store_true")
    a = p.parse_args()

    try:
        import numpy  # noqa: F401
    except ImportError:
        sys.exit("python3-numpy is needed")
    import actions  # noqa: F401
    import operate  # noqa: F401
    import reports  # noqa: F401
    import scenarios

    selected = []
    for name, function, modes in scenarios.cases():
        if a.patterns and not any(fnmatch.fnmatch(name, x) for x in a.patterns):
            continue
        if any(fnmatch.fnmatch(name, x) for x in a.exclude):
            continue
        selected += [(name, function, m) for m in modes if a.mode in (m, "both")]

    if a.list:
        for name, function, mode in selected:
            print(f"{name:34}{mode:8}{(scenarios.TESTS[function].run.__doc__ or '').strip().splitlines()[0]}")
        return 0
    if not selected:
        sys.exit("no test matches")

    missing = [t for t in TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(f"missing programs: {', '.join(missing)}")
    binary = shutil.which(a.binary)
    if binary is None:
        sys.exit(f"{a.binary} is not an executable. Use --binary")

    artifacts = Path(a.artifacts).resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    Path(a.workdir).mkdir(parents=True, exist_ok=True)
    options = {"binary": os.path.abspath(binary), "workdir": os.path.abspath(a.workdir), "artifacts": str(artifacts),
               "seed": a.seed, "minutes": a.minutes, "keep": a.keep, "retries": a.retries}

    # To stop everything: the tests that are running end what they started
    signal.signal(signal.SIGTERM, lambda *_: [p.terminate() for p in multiprocessing.active_children()] and sys.exit(143))

    results, start = [], time.monotonic()
    with ProcessPoolExecutor(a.jobs) as pool:
        for f in as_completed([pool.submit(execute, *case, options) for case in selected]):
            r = f.result()
            results.append(r)
            text = "; ".join(r["notes"])
            print(f"{r['status'].upper():6}{r['test']:34}{r['mode']:8}{r['seconds']:6.1f} s  {text}", flush=True)
            if r["status"] != "pass":
                print("      " + r["detail"].strip().replace("\n", "\n      "), flush=True)

    results.sort(key=lambda r: (r["test"], r["mode"]))
    (artifacts / "results.json").write_text(json.dumps({"binary": options["binary"], "seed": a.seed,
                                                       "results": results}, indent=1))
    junit(results, artifacts / "junit.xml")
    count = {s: sum(r["status"] == s for r in results) for s in ("pass", "fail", "error", "skip")}
    print(f"\n{count['pass']} passed, {count['fail']} failed, {count['error']} errors, {count['skip']} skipped "
          f"in {time.monotonic() - start:.0f} s. Report: {artifacts}")
    return 1 if count["fail"] or count["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
