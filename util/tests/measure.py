#!/usr/bin/env python3
"""Put together what the tests reached: how many pass, how much of the code ran, and how much of what a user can do was tested.

It reads the results of run.py. The controls of the window are found in the source code. The builds for coverage tell which
of them were operated, and the tests which settings changed because of that. Nobody has to declare it."""

import argparse
import collections
import fnmatch
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from interface_handlers import inventory  # noqa: E402

ROOT = Path(__file__).parents[2]
CATEGORIES = {
    "Sound": "passthrough known* designs_match* order repeated_effect source_rate* bad_samples* continuous* sidechain.* "
             "echo_canceller.* impulse* sofa_* speech_processor_overload autogain* level_meter old_sound* same_sound* second_player "
             "channels_together* late_channel* small_blocks* video_clock record_our_sink* noise_models* test_signals*",
    "Changes while playing": "reorder* bypass_while* random_changes* remove_in_use* clock_changes* quick_changes* noise_remover* too_slow_noise_remover inactivity_countdown "
                             "sidechain_* pause_and_resume* fft_planner* every_control*",
    "Devices and applications": "device* default_device* idle* two_cards* output_arrives* microphone_arrives* headphones* "
                                "choose_devices volume_of_our_sink one_device* both_channels* chosen_destination* exclude* blocklist enabled_streams* other_streams*",
    "Microphone": "input_* audio_sharing microphone_* real_microphone* echo_canceller_output*",
    "Presets and files": "autoload* broken_presets* manage_* rename_* read_only* deleted_folder* import_* right_preset* "
                         "remembered* preset_added* community* old_version* equalizer_* export_presets presets_window",
    "Window": "list_of_effects excluded_apps_dialog search_lists* every_native* calf_windows pages effect_pages* operate_* shortcuts global_shortcuts tray_* main_* choose_noise_model close_dialogs display_after* pipewire_page every_saved* window_* native_windows* themes* "
              "lists_change* hearing_test*",
    "Commands": "start_options local_server* command_line* second_instance without_display*",
    "Start, end and recovery": "start_* settings_survive* pipewire_restart* session_manager* ready_quickly* restart_after*",
    "Long and heavy use": "memory* audio_thread* start_repeatedly",
    "The tests themselves": "self_check*",
}
LEVELS = ("not tested", "it runs", "it changes something", "its result is checked")


def category(test):
    fits = [c for c, patterns in CATEGORIES.items() if any(fnmatch.fnmatch(test, p) for p in patterns.split())]
    # The longest pattern decides when there are several
    best = lambda c: max(len(p) for p in CATEGORIES[c].split() if fnmatch.fnmatch(test, p))
    return max(fits, key=best) if fits else None


def load(paths):
    return [r for p in paths for r in json.loads(Path(p).read_text())["results"]]


def base(property_name):
    return re.sub(r"\d+", "", property_name).lower()


def controls(results, folder):
    """The level of every control of the window."""
    passed = [r for r in results if r["status"] == "pass"]
    # What each test checks, besides what it tells itself. It counts only if the control was operated in that test
    table = json.loads((Path(__file__).parent / "features.json").read_text())["Proofs"]
    proofs = lambda r: {*r.get("proves", ()), *(x for p, names in table.items() if fnmatch.fnmatch(r["test"], p) for x in names)}
    rows = []
    for h in inventory(folder):
        who = [r for r in passed if h["id"] in r.get("interface", {})]
        changed = {base(c) for r in who for c in r["interface"][h["id"]]}
        names = {f'{h["file"]}: {h["label"]}', f'{h["file"]}.{h["object"]}'}
        writes = {base(w) for w in h["writes"]}
        if any(names & proofs(r) for r in who):
            level = 3
        elif changed and (writes & changed or not writes):
            level = 2
        else:
            level = 1 if who else 0
        rows.append({**h, "level": level})
    return rows


def features(results, machine):
    """The level of everything else, from the list of features.json."""
    status = collections.defaultdict(set)
    for r in results:
        status[r["test"]].add(r["status"])
    rows = []
    for group, entries in json.loads((Path(__file__).parent / "features.json").read_text()).items():
        if group == "Proofs":
            continue
        for name, tests in entries.items() if isinstance(entries, dict) else ():
            row = {"group": group, "name": name, "level": 0, "why": ""}
            if isinstance(tests, dict) and "hardware" in tests:
                row.update(level=None, why="needs " + tests["hardware"])
            elif isinstance(tests, dict):
                good = machine and all(machine.get(t) for t in tests["machine"])
                row.update(level=3 if good else 0, why="" if good else "only in a virtual machine: " + ", ".join(tests["machine"]))
            elif tests:
                # With ~ the test only knows that the sound changes, and not that it is the right one
                best = 2 if any(p.startswith("~") for p in tests) else 3
                tests = [p.lstrip("~") for p in tests]
                found = [{s for t, v in status.items() if fnmatch.fnmatch(t, p) for s in v} for p in tests]
                good = all("pass" in f and not f & {"fail", "error"} for f in found)
                row.update(level=best if good else 0, why="" if good else "not run, or not passed: " + ", ".join(
                    p for p, f in zip(tests, found) if "pass" not in f or f & {"fail", "error"}))
            else:
                row["why"] = "there is no test"
            rows.append(row)
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--results", required=True, nargs="+", help="results.json of the normal build, one or several. It decides what passes")
    p.add_argument("--marked", nargs="+", help="results.json of the build for coverage. Default: the same")
    p.add_argument("--code", help="the file of gcovr --json-summary")
    p.add_argument("--machine", help='what passes in virtual machines, as {"test": true}')
    p.add_argument("--known", help="failures that are known, as {\"test.mode\": \"reason\"}",
                   default=str(Path(__file__).parent / "known_failures.json"))
    p.add_argument("--least", type=float, default=80, help="least coverage of lines and of functionality, in %%")
    p.add_argument("--passing", type=float, default=95, help="least share of the tests that pass, in %%, of each version")
    p.add_argument("--html", help="write the report here too")
    p.add_argument("--missing", action="store_true", help="list everything that is not tested")
    a = p.parse_args()

    results, marked = load(a.results), load(a.marked or a.results)
    known = json.loads(Path(a.known).read_text()) if Path(a.known).exists() else {}
    wrong, tables = [], []

    # Tests
    rows, unsorted = collections.OrderedDict((c, collections.Counter()) for c in CATEGORIES), []
    for r in results:
        c = category(r["test"])
        if c is None:
            unsorted.append(r["test"])
            continue
        s = r["status"] if r["status"] in ("pass", "skip") else \
            "known" if f'{r["test"]}.{r["mode"]}' in known else "fail"
        rows[c][s] += 1
        rows[c]["again"] += s == "pass" and any(n.startswith("ATTEMPT") for n in r["notes"])
    if unsorted:
        wrong.append(f"these tests have no category: {', '.join(sorted(set(unsorted)))}")
    total = sum(rows.values(), collections.Counter())
    rate = lambda c: f'{100 * c["pass"] / (c["pass"] + c["fail"] + c["known"]):.1f}%' if c["pass"] + c["fail"] + c["known"] else "-"
    tables.append(("Tests", ("Category", "Pass", "Fail", "Known failure", "Skipped", "Passed the 2nd time", "Rate"), [
        (n, c["pass"], c["fail"], c["known"], c["skip"], c["again"], rate(c)) for n, c in [*rows.items(), ("All", total)] if c]))

    # Both versions have to reach the limit. Every failure is listed, also above it: the aim is that all pass
    failing, second = [], []
    for version, of in (("normal", results), ("for coverage", marked if a.marked else [])):
        ran = [r for r in of if r["status"] != "skip"]
        bad = sorted(f'{r["test"]}.{r["mode"]}' for r in ran if r["status"] != "pass")
        failing += [(x, version, known.get(x, "")) for x in bad]
        second += [(f'{r["test"]}.{r["mode"]}', version) for r in ran
                   if r["status"] == "pass" and any(n.startswith("ATTEMPT") for n in r["notes"])]
        if of and (not ran or 100 * (len(ran) - len(bad)) / len(ran) < a.passing):
            share_passing = 100 * (len(ran) - len(bad)) / max(1, len(ran))
            wrong.append(f"{share_passing:.1f}% of the tests of the version {version} pass, less than {a.passing:g}%")
    for title, head, body in (("Tests that fail", ("Test", "Version", "Known reason"), failing),
                              ("Passed only the 2nd time", ("Test", "Version"), second)):
        if body:
            tables.append((title, head, body))

    # Code
    if a.code:
        code = json.loads(Path(a.code).read_text())
        tables.append(("Code in C++", ("", "Ran", "All", "Coverage"), [
            (n.capitalize(), code[f"{k}_covered"], code[f"{k}_total"], f'{code[f"{k}_percent"]:.1f}%')
            for n, k in (("lines", "line"), ("functions", "function"), ("branches", "branch"))]))
        if code["line_percent"] < a.least:
            wrong.append(f'the tests run {code["line_percent"]:.1f}% of the lines, less than {a.least:g}%')

    # What the user can do
    window = controls(marked, ROOT / "src/contents/ui")
    other = features(results, json.loads(Path(a.machine).read_text()) if a.machine else {})
    groups = collections.OrderedDict([("Controls of the window", window)])
    for f in other:
        groups.setdefault(f["group"], []).append(f)
    lines, every = [], [x for g in groups.values() for x in g]
    share = lambda g: 100 * sum((x["level"] or 0) >= 2 for x in g) / max(1, sum(x["level"] is not None for x in g))
    for name, g in [*groups.items(), ("All", every)]:
        n = collections.Counter(x["level"] for x in g)
        lines.append((name, sum(v for k, v in n.items() if k is not None), n[0], n[1], n[2], n[3], n[None], f"{share(g):.1f}%"))
    tables.append(("What a user can do", ("", "All", *(x.capitalize() for x in LEVELS), "Needs hardware", "Tested"), lines))
    average = sum(share(g) for g in groups.values()) / len(groups)
    if share(every) < a.least:
        wrong.append(f"{share(every):.1f}% of the functionality is tested, less than {a.least:g}%")

    unknown = {x for names in json.loads((Path(__file__).parent / "features.json").read_text())["Proofs"].values() for x in names} \
        - {f'{h["file"]}: {h["label"]}' for h in window} - {f'{h["file"]}.{h["object"]}' for h in window}
    if unknown:
        wrong.append(f"features.json has controls that do not exist: {', '.join(sorted(unknown))}")

    crossed = [h["id"] for h in window if len(h["writes"]) == 1
               and (s := re.findall(r"(?:DB|Db\w*)\.(\w+)", h["shows"])) and h["writes"][0] not in s]
    if crossed:
        wrong.append(f"these controls show one setting and change another: {', '.join(crossed)}")

    for title, head, body in tables:
        width = [max(len(str(r[i])) for r in (head, *body)) for i in range(len(head))]
        print(f"\n{title}\n")
        for r in (head, *body):
            print("  " + "  ".join(str(x).ljust(w) if i == 0 else str(x).rjust(w) for i, (x, w) in enumerate(zip(r, width))))
    print(f"\n  The average of the {len(groups)} groups, each with the same weight, is {average:.1f}%")

    missing = [(h["file"], f'{h["label"] or h["object"] or h["kind"]} ({h["id"]})', LEVELS[h["level"]]) for h in window
               if h["level"] < 2] + [(f["group"], f["name"], f["why"]) for f in other if (f["level"] or 0) < 2]
    if a.missing:
        print("\nNot tested\n")
        for m in missing:
            print("  " + " | ".join(m))
    if a.html:
        cell = lambda tag, x: f"<{tag}>{html.escape(str(x))}</{tag}>"
        table = lambda head, body: "<table><tr>" + "".join(cell("th", x) for x in head) + "</tr>" + "".join(
            "<tr>" + "".join(cell("td", x) for x in r) + "</tr>" for r in body) + "</table>"
        Path(a.html).write_text(
            '<!doctype html><meta charset="utf-8"><title>Easy Effects: what the tests reach</title><style>body{font:16px/1.5 '
            "system-ui;max-width:1000px;margin:40px auto;padding:0 20px;color-scheme:light dark}table{border-collapse:collapse;"
            "margin:12px 0 32px}td,th{padding:5px 12px;border-bottom:1px solid #8886;text-align:left}td:not(:first-child)"
            "{font-variant-numeric:tabular-nums}</style><h1>What the tests reach</h1>"
            + ("<p><strong>Below the limits:</strong> " + html.escape("; ".join(wrong)) if wrong else "<p>Everything is above the limits.")
            + "".join(f"<h2>{t}</h2>{table(h, b)}" for t, h, b in tables)
            + f"<h2>Not tested ({len(missing)})</h2>{table(('Where', 'What', 'How far'), missing)}")
    print("\n" + ("\n".join(f"BELOW THE LIMIT: {w}" for w in wrong) or "Everything is above the limits."))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
