#!/usr/bin/env python3
"""Write the list of tests and their results into TESTING.md, from the results of a full run.

    util/tests/document.py test-results/full

Only the text between the two markers is replaced."""
import inspect
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent / "integration")]
import actions  # noqa: E402, F401
import operate  # noqa: E402, F401
import reports  # noqa: E402, F401
import scenarios  # noqa: E402
from measure import CATEGORIES, category  # noqa: E402

BEGIN, END = "<!-- results: written by util/tests/document.py -->", "<!-- end of results -->"


def results(folder, build):
    return {(r["test"], r["mode"]): r for p in folder.glob(f"results-{build}-*/results.json")
            for r in json.loads(p.read_text())["results"]}


def outcome(found):
    """What happened to all the runs of one function with one build."""
    if not found:
        return "not run"
    count = Counter(r["status"] for r in found)
    again = sum(r["status"] == "pass" and "ATTEMPT" in r["detail"] for r in found)
    failed = count["fail"] + count["error"]
    parts = [f"**{failed} FAIL**"] if failed else []
    parts += [f"{count['pass']} pass"] if count["pass"] else []
    parts += [f"{count['skip']} skipped"] if count["skip"] else []
    parts += [f"{again} at the 2nd try"] if again else []
    return ", ".join(parts)


def description(function):
    text = inspect.getdoc(scenarios.TESTS[function].run) or ""
    return " ".join(text.split("\n\n")[0].split()).replace("|", "/")


def main():
    folder = Path(sys.argv[1])
    normal, coverage = results(folder, "normal"), results(folder, "coverage")
    if not normal or not coverage:
        sys.exit(f"no results in {folder}")
    functions = {}  # function -> its runs
    for name, function, modes in scenarios.cases():
        functions.setdefault(function, []).extend((name, m) for m in modes)

    out = [BEGIN, "", "### Figures", "", "```", (folder / "report.txt").read_text().split("\nNot tested\n")[0].strip(), "```", ""]

    out += ["### Every test", "",
            "A *run* is one test in one of its cases and designs. `nodes` uses one PipeWire node for each effect, `single`",
            "runs them all in one node.", ""]
    for name in CATEGORIES:
        rows = [f for f in functions if category(functions[f][0][0]) == name]
        if not rows:
            continue
        out += [f"#### {name}", "", "| Test | What it checks | Runs | Normal build | Coverage build |", "|---|---|---|---|---|"]
        for f in sorted(rows):
            runs = functions[f]
            out.append(f"| `{f}` | {description(f)} | {len(runs)} | {outcome([normal[r] for r in runs if r in normal])} "
                       f"| {outcome([coverage[r] for r in runs if r in coverage])} |")
        out.append("")

    out += ["### Failed and skipped runs, with the reason", "", "| Run | Build | Result | Reason |", "|---|---|---|---|"]
    for build, found in (("normal", normal), ("coverage", coverage)):
        for (test, mode), r in sorted(found.items()):
            if r["status"] != "pass" or "ATTEMPT" in r["detail"]:
                status = "2nd try" if r["status"] == "pass" else r["status"]
                reason = " ".join(r["detail"].split()).replace("|", "/")
                out.append(f"| `{test}` {mode} | {build} | {status} | {reason[:220]} |")

    report = (folder / "report.txt").read_text()
    missing = report.split("\nNot tested\n")[1].strip().splitlines() if "\nNot tested\n" in report else []
    out += ["", "### Everything that a user can do and that no test checks", "", "```"]
    out += [x.strip() for x in missing if x.startswith("  ")] + ["```", "", END]

    page = ROOT / "TESTING.md"
    text = page.read_text()
    page.write_text(re.sub(f"{re.escape(BEGIN)}.*{re.escape(END)}", lambda _: "\n".join(out), text, flags=re.S))
    print(f"{page}: {len(functions)} tests")


if __name__ == "__main__":
    main()
