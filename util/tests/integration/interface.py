#!/usr/bin/env python3
"""List or click the controls of the running application.

It is a separate program because the accessibility bus address is read from the
environment when the library is loaded."""

import subprocess
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402


def walk(node, depth=0):
    if node is None or depth > 40:
        return
    yield node
    for i in range(node.get_child_count()):
        try:
            yield from walk(node.get_child_at_index(i), depth + 1)
        except Exception:  # the control was removed meanwhile
            pass


def controls():
    for node in walk(Atspi.get_desktop(0)):
        try:
            box = node.get_component_iface() and Atspi.Component.get_extents(node, Atspi.CoordType.SCREEN)
            if node.get_name() and box and box.width > 0:
                yield node.get_name(), box
        except Exception:
            pass


if sys.argv[1] == "list":
    print("\n".join(n for n, _ in controls()))
else:
    for _ in range(20):
        found = [b for n, b in controls() if n == sys.argv[2]]
        if found:
            break
        time.sleep(0.5)
    else:
        sys.exit(f"there is no control {sys.argv[2]!r} in {sorted({n for n, _ in controls() if '<' not in n})}")
    b = found[0 if sys.argv[3:] == ["first"] else -1]
    subprocess.run(["xdotool", "mousemove", str(b.x + b.width // 2), str(b.y + b.height // 2), "sleep", "0.2",
                    "click", "1"], check=True)
