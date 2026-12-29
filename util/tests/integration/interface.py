#!/usr/bin/env python3
"""List, click or write in the controls of the running application.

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
elif sys.argv[2:3] != [""]:
    # "<name" and ">name" are what is at the left and right of the control, for those without a name
    side = {"<": -1, ">": 1}.get(sys.argv[2][0], 0)
    name = sys.argv[2][abs(side):]
    for _ in range(20):
        found = [b for n, b in controls() if n == name]
        if found:
            break
        time.sleep(0.5)
    else:
        sys.exit(f"there is no control {sys.argv[2]!r} in {sorted({n for n, _ in controls() if '<' not in n})}")
    b = found[0 if sys.argv[3:] == ["first"] else -1]
    x = {-1: b.x - 60, 0: b.x + b.width // 2, 1: b.x + b.width + 60}[side]
    subprocess.run(["xdotool", "mousemove", str(x), str(b.y + b.height // 2), "sleep", "0.2", "click", "1"], check=True)
if sys.argv[1] == "type":  # replace the text of the control, or without a name, of the one in use
    subprocess.run(["xdotool", "sleep", "0.3", "key", "ctrl+a", "type", "--delay", "40", "--", sys.argv[3]], check=True)
